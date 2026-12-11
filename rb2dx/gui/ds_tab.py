import os
import shutil
import threading
import tkinter as tk
import traceback
from tkinter import filedialog, messagebox, ttk

from rb3ds.names import (BADGE_COLORS, DEFAULT_LABEL_TITLE, ICON_MODES,
                         KEYS_FROM_LABEL, KEYS_LABELS, fmt_len, keys_summary,
                         parts_summary)

from .common import PAD, PathRow, ScrollFrame, Section, credit

ROM_TYPES = [("Nintendo DS ROM", "*.nds"), ("All files", "*.*")]
QUALITIES = ("original", "high", "compact")
MEGA09 = "https://github.com/Mega-09"


class DSTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=PAD)
        self.app = app
        self.busy = False
        self._loading = False
        self.packages = {}
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        credits = ttk.Frame(self)
        credits.grid(row=0, column=0, sticky="w", pady=(0, 6))
        credit(credits, "Mega-09", MEGA09)

        self.book = ttk.Notebook(self)
        self.book.grid(row=1, column=0, sticky="nsew")
        setup = ScrollFrame(self.book)
        songs = ScrollFrame(self.book)
        self.build_page = ttk.Frame(self.book, padding=(0, PAD, 0, 0))
        self.book.add(setup, text="  Setup  ")
        self.book.add(songs, text="  Songs  ")
        self.book.add(self.build_page, text="  Build  ")

        top = setup.body
        top.columnconfigure(0, weight=1)
        rom = Section(top, "ROM")
        rom.grid(row=1, column=0, sticky="nsew")
        self.base = PathRow(
            rom, "Rock Band 3 (USA)", kind="open", filetypes=ROM_TYPES,
            hint="A clean copy of the game. It never gets changed.",
            on_change=self.base_changed)
        self.out = PathRow(rom, "Save the ROM as", kind="save",
                           filetypes=ROM_TYPES, extension=".nds",
                           on_change=self.push)
        self.library = PathRow(
            rom, "Converted songs", hint="Where imported songs go. Your "
            "originals are never touched.",
            on_change=self.library_changed)
        self.quality = tk.StringVar()
        rom.add_row("Audio quality", ttk.Combobox(
            rom, textvariable=self.quality, values=QUALITIES, width=12,
            state="readonly"), hint="Original is about 2.6 MB a minute, "
            "compact about 2 MB.")
        self.keys = tk.StringVar()
        rom.add_row("Keys part", ttk.Combobox(
            rom, textvariable=self.keys, values=list(KEYS_LABELS.values()),
            width=26, state="readonly"), hint="The DS has no keys, so keys "
            "go on guitar or bass.")

        label = Section(top, "ROM name and icon")
        label.grid(row=1, column=1, sticky="nsew", padx=(PAD, 0))
        self.label_on = tk.BooleanVar()
        label.add_row("", ttk.Checkbutton(
            label, text="Change the name and icon flashcarts show",
            variable=self.label_on, command=self.push))
        self.title_text = tk.Text(label, width=30, height=3,
                                  font=("Segoe UI", 9), wrap="none")
        self.title_text.bind("<FocusOut>", lambda e: self.push())
        label.add_row("Title (3 lines)", self.title_text)
        self.icon_mode = tk.StringVar()
        label.add_row("Icon", ttk.Combobox(
            label, textvariable=self.icon_mode, values=ICON_MODES,
            state="readonly", width=26))
        badge = ttk.Frame(label)
        self.badge = tk.StringVar()
        self.badge_color = tk.StringVar()
        ttk.Entry(badge, textvariable=self.badge, width=9).pack(side="left")
        ttk.Combobox(badge, textvariable=self.badge_color,
                     values=list(BADGE_COLORS), state="readonly",
                     width=8).pack(side="left", padx=(6, 0))
        label.add_row("Badge", badge)
        self.icon_path = PathRow(
            label, "Icon image", kind="open",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp *.gif *.webp"),
                       ("All files", "*.*")], on_change=self.icon_changed)
        box = tk.Frame(label, width=100, height=100)
        box.grid(row=0, column=3, rowspan=label._row, sticky="n", padx=(PAD, 0))
        box.pack_propagate(False)
        self.preview = tk.Label(box, relief="sunken", background="#d8d8d8",
                                foreground="#444")
        self.preview.pack(fill="both", expand=True)
        self._preview_img = None
        self._banner = None
        self._banner_path = None
        for var in (self.quality, self.keys, self.icon_mode, self.badge,
                    self.badge_color):
            var.trace_add("write", lambda *_: self.push())
        for var in (self.label_on, self.icon_mode, self.badge,
                    self.badge_color):
            var.trace_add("write", lambda *_: self.update_preview())

        page = songs.body
        page.columnconfigure(0, weight=1)
        lists = ttk.PanedWindow(page, orient="horizontal")
        lists.grid(row=0, column=0, sticky="nsew")

        lib = ttk.LabelFrame(lists, text=" Converted songs ", padding=6)
        lists.add(lib, weight=1)
        lib.rowconfigure(0, weight=1)
        lib.columnconfigure(0, weight=1)
        cols = ("title", "artist", "len", "parts", "keys", "art")
        self.lib_tree = ttk.Treeview(lib, columns=cols, show="headings",
                                     selectmode="extended")
        for col, width, text in zip(
                cols, (150, 120, 45, 120, 100, 35),
                ("Title", "Artist", "Length", "Charted parts", "Keys", "Art")):
            self.lib_tree.heading(col, text=text)
            self.lib_tree.column(col, width=width, anchor="w")
        self.lib_tree.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(lib, orient="vertical", command=self.lib_tree.yview)
        bar.grid(row=0, column=1, sticky="ns")
        self.lib_tree.configure(yscrollcommand=bar.set)
        self.lib_tree.bind("<Double-1>", lambda e: self.edit_song())
        buttons = ttk.Frame(lib)
        buttons.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Button(buttons, text="Import a song folder...",
                   command=self.import_one).pack(side="left")
        ttk.Button(buttons, text="Import CON files...",
                   command=self.import_cons).pack(side="left", padx=(6, 0))
        ttk.Button(buttons, text="Import a folder of songs...",
                   command=self.import_many).pack(side="left", padx=(6, 0))
        buttons2 = ttk.Frame(lib)
        buttons2.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Button(buttons2, text="Edit info...",
                   command=self.edit_song).pack(side="left")
        ttk.Button(buttons2, text="Delete",
                   command=self.delete_song).pack(side="left", padx=(6, 0))
        self.import_row = ttk.Frame(lib)
        self.import_row.grid(row=3, column=0, columnspan=2, sticky="ew",
                             pady=(6, 0))
        self.import_bar = ttk.Progressbar(self.import_row, mode="determinate",
                                          length=160)
        self.import_bar.pack(side="left")
        self.import_text = ttk.Label(self.import_row, text="",
                                     foreground="#444")
        self.import_text.pack(side="left", padx=(PAD, 0))
        self.import_row.grid_remove()

        game = ttk.LabelFrame(lists, text=" Game setlist ", padding=6)
        lists.add(game, weight=1)
        game.rowconfigure(0, weight=1)
        game.columnconfigure(0, weight=1)
        cols = ("n", "retail", "custom")
        self.slot_tree = ttk.Treeview(game, columns=cols, show="headings",
                                      selectmode="browse", height=12)
        for col, width, text in zip(cols, (30, 210, 210),
                                    ("#", "Retail song", "Replaced with")):
            self.slot_tree.heading(col, text=text)
            self.slot_tree.column(col, width=width, anchor="w")
        self.slot_tree.tag_configure("custom", foreground="#0a6b2a")
        self.slot_tree.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(game, orient="vertical",
                            command=self.slot_tree.yview)
        bar.grid(row=0, column=1, sticky="ns")
        self.slot_tree.configure(yscrollcommand=bar.set)
        self.slot_tree.bind("<Double-1>", lambda e: self.assign())
        buttons = ttk.Frame(game)
        buttons.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Button(buttons, text="Replace with the selected song",
                   command=self.assign).pack(side="left")
        ttk.Button(buttons, text="Restore the retail song",
                   command=self.unassign).pack(side="left", padx=(6, 0))
        ttk.Button(buttons, text="Fill the rest",
                   command=self.autofill).pack(side="left", padx=(6, 0))
        extra = ttk.Frame(game)
        extra.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        extra.columnconfigure(0, weight=1)
        ttk.Label(extra, text="Extra songs on top of the 25 (experimental)",
                  font=("TkDefaultFont", 9, "bold")).grid(row=0, column=0,
                                                          sticky="w")
        self.extra_tree = ttk.Treeview(extra, columns=("song",),
                                       show="headings", height=3,
                                       selectmode="browse")
        self.extra_tree.heading("song", text="Song")
        self.extra_tree.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        row = ttk.Frame(extra)
        row.grid(row=2, column=0, sticky="w", pady=(4, 0))
        ttk.Button(row, text="Add the selected song",
                   command=self.add_extra).pack(side="left")
        ttk.Button(row, text="Remove",
                   command=self.remove_extra).pack(side="left", padx=(6, 0))
        ttk.Label(extra, foreground="#8a5a00", justify="left", wraplength=420,
                  text="These play, but the save only holds 25 songs so scores "
                       "might not save. Back up your save first.").grid(
            row=3, column=0, sticky="w", pady=(4, 0))

        bottom = self.build_page
        bottom.columnconfigure(0, weight=1)
        bottom.rowconfigure(1, weight=1)
        controls = ttk.Frame(bottom)
        controls.grid(row=0, column=0, sticky="ew")
        self.build_btn = ttk.Button(controls, text="Build the ROM",
                                    command=self.build)
        self.build_btn.pack(side="left")
        self.progress = ttk.Progressbar(controls, mode="indeterminate",
                                        length=180)
        self.progress.pack(side="left", padx=PAD)
        self.stage = ttk.Label(controls, text="", foreground="#444")
        self.stage.pack(side="left")
        ttk.Button(controls, text="Open the song folder",
                   command=self.open_library).pack(side="right")
        self.log_box = tk.Text(bottom, wrap="word", height=6,
                               font=("Consolas", 9), background="#1d1f21",
                               foreground="#d8d8d8", relief="flat",
                               state="disabled")
        self.log_box.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        self.log_box.tag_configure("bad", foreground="#ff8a80")
        self.log_box.tag_configure("good", foreground="#9fd68a")

        self._load()
        self.refresh_library()


    @property
    def ds(self):
        return self.app.settings.ds

    @property
    def library_dir(self):
        chosen = self.ds.get("library")
        if chosen:
            return chosen
        work = self.app.settings.work
        return os.path.join(work, "ds_library") if work else ""

    def _load(self):
        ds = self.ds
        label = ds.get("label") or {}
        self._loading = True
        self.base.set(ds.get("base_rom"))
        self.out.set(ds.get("out_rom"))
        self.library.set(ds.get("library"))
        self.quality.set(ds.get("quality") if ds.get("quality") in QUALITIES
                         else "original")
        self.keys.set(KEYS_LABELS.get(ds.get("keys_mode"), KEYS_LABELS["auto"]))
        self.label_on.set(bool(label.get("enabled", True)))
        self.title_text.delete("1.0", "end")
        self.title_text.insert("1.0", label.get("title", DEFAULT_LABEL_TITLE))
        self.icon_mode.set(label.get("icon_mode", ICON_MODES[1]))
        self.badge.set(label.get("badge", "CUSTOM"))
        self.badge_color.set(label.get("badge_color", "Red"))
        self.icon_path.set(label.get("icon_path", ""))
        self._loading = False
        self.update_preview()

    def label_settings(self):
        return {"enabled": bool(self.label_on.get()),
                "title": self.title_text.get("1.0", "end").strip("\n"),
                "icon_mode": self.icon_mode.get(), "badge": self.badge.get(),
                "badge_color": self.badge_color.get(),
                "icon_path": self.icon_path.get()}

    def push(self):
        if self._loading:
            return
        ds = self.ds
        ds["base_rom"] = self.base.get()
        ds["out_rom"] = self.out.get()
        ds["library"] = self.library.get()
        ds["quality"] = self.quality.get() or "original"
        ds["keys_mode"] = KEYS_FROM_LABEL.get(self.keys.get(), "auto")
        ds["label"] = self.label_settings()
        self.app.settings.save()

    def base_changed(self):
        if self._loading:
            return
        base = self.base.get()
        if base and not self.out.get():
            self.out.set(os.path.splitext(base)[0] + " (Custom).nds")
        self.push()
        self.update_preview()
        if os.path.isfile(base):
            self.load_rom_songs()

    def icon_changed(self):
        if self._loading:
            return
        if self.icon_path.get() and "Custom" not in self.icon_mode.get():
            self.icon_mode.set(ICON_MODES[2])
        self.push()
        self.update_preview()

    def base_banner(self):
        path = self.base.get()
        if path != self._banner_path:
            self._banner_path = path
            self._banner = None
            if path and os.path.isfile(path):
                from rb3ds.banner import read_banner
                try:
                    self._banner = read_banner(path)
                except OSError:
                    pass
        return self._banner

    def update_preview(self):
        if self._loading:
            return
        try:
            from PIL import Image, ImageTk
            from rb3ds.banner import Banner, add_badge, fit_icon
            data = self.base_banner()
            original = Banner(data).icon() if data else None
            label = self.label_settings()
            img = original
            if label["enabled"]:
                mode = label["icon_mode"]
                if "Custom" in mode:
                    path = label["icon_path"]
                    img = fit_icon(Image.open(path)) if os.path.isfile(path) else None
                if img is not None and "badge" in mode:
                    img = add_badge(img, label["badge"],
                                    BADGE_COLORS.get(label["badge_color"]))
                if img is not None and data:
                    banner = Banner(data)
                    banner.set_icon(img)
                    img = banner.icon()
            if img is None:
                self.preview.configure(
                    image="", text="Choose an\nimage" if original else "Choose\nthe ROM")
                return
            shown = Image.new("RGBA", img.size, (216, 216, 216, 255))
            shown.alpha_composite(img)
            self._preview_img = ImageTk.PhotoImage(
                shown.resize((96, 96), Image.NEAREST))
            self.preview.configure(image=self._preview_img, text="")
        except Exception as exc:
            self.preview.configure(image="", text="No\npreview")
            self.log("Icon preview: %s" % exc, "bad")

    def library_changed(self):
        if self._loading:
            return
        self.push()
        self.refresh_library()


    def log(self, message, tag=None):
        self.app.post("call", lambda: self._write(str(message), tag))

    def _write(self, text, tag=None):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text.rstrip() + "\n", tag or ())
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def run_bg(self, label, fn, done=None):
        if self.busy:
            messagebox.showinfo("Busy", "Wait for the current task to finish.")
            return
        self.busy = True
        self.stage.config(text=label)
        self.progress.start(12)
        self.build_btn.state(["disabled"])
        ffmpeg = self.app.settings.tools.get("ffmpeg")
        node = self.app.settings.tools.get("node")

        def work():
            error = None
            try:
                from rb3ds import audio, unplugged
                audio.FFMPEG = ffmpeg
                unplugged.NODE = node
                fn()
            except Exception as exc:
                error = exc
                self.log("ERROR: %s" % exc, "bad")
                self.log(traceback.format_exc(), "bad")
            self.app.post("call", lambda: self._finished(error, done))

        threading.Thread(target=work, daemon=True).start()

    def _finished(self, error, done):
        self.busy = False
        self.progress.stop()
        self.stage.config(text="" if error is None else "Failed, see the log.")
        self.build_btn.state(["!disabled"])
        if done:
            done(error)


    def refresh_library(self):
        library = self.library_dir
        packages = {}
        if library and os.path.isdir(library):
            from rb3ds.package import SongPackage
            for name in sorted(os.listdir(library)):
                path = os.path.join(library, name)
                if os.path.exists(os.path.join(path, "song.json")):
                    try:
                        pkg = SongPackage(path)
                    except (OSError, ValueError, KeyError):
                        continue
                    packages[pkg.song_id] = pkg
        self.packages = packages
        self.lib_tree.delete(*self.lib_tree.get_children())
        for sid, pkg in sorted(packages.items(), key=lambda kv: (
                kv[1].meta["artist"].lower(), kv[1].meta["title"].lower())):
            m = pkg.meta
            self.lib_tree.insert("", "end", iid=sid, values=(
                m["title"], m["artist"], fmt_len(m["length_ms"]),
                parts_summary(m), keys_summary(m),
                "yes" if m.get("art_files") else "-"))
        ds = self.ds
        ds["assign"] = {k: v for k, v in (ds.get("assign") or {}).items()
                        if v in packages}
        ds["extras"] = [v for v in ds.get("extras") or [] if v in packages]
        self.refresh_slots()

    def selected_pkg(self):
        chosen = self.lib_tree.selection()
        if not chosen:
            messagebox.showinfo("Pick a song",
                                "Choose one of the converted songs first.")
            return None
        return self.packages.get(chosen[0])

    def _import(self, sources):
        library = self.library_dir
        if not library:
            messagebox.showinfo("Choose a folder",
                                "Set where converted songs are kept, or set "
                                "a work folder on the Setup page.")
            return
        os.makedirs(library, exist_ok=True)
        self.push()
        quality = self.ds["quality"]
        keys_mode = self.ds["keys_mode"]
        failures = []
        total = len(sources)
        if not self.busy:
            self.import_bar.configure(maximum=total, value=0)
            self.import_text.config(text="Importing %d..." % total)
            self.import_row.grid()

        def show(text, value=None):
            def apply():
                self.import_text.config(text=text)
                if value is not None:
                    self.import_bar.configure(value=value)
            self.app.post("call", apply)

        def short(text):
            return text if len(text) <= 60 else text[:57] + "..."

        def work():
            from rb3ds import package
            done = 0
            for i, source in enumerate(sources):
                where = "%d of %d" % (i + 1, total)
                show("%s: %s" % (where, short(os.path.basename(source))), i)

                def log(message, tag=None, where=where):
                    self.log(message, tag)
                    text = str(message)
                    if text.startswith('Importing "'):
                        name = text[len('Importing "'):].rsplit('" from ', 1)[0]
                        show("%s: %s" % (where, short(name)))
                try:
                    done += len(package.import_any(
                        source, library, quality, {"keys_mode": keys_mode},
                        log=log))
                except Exception as exc:
                    failures.append("%s: %s" % (os.path.basename(source), exc))
                    self.log("Could not import %s: %s" % (source, exc), "bad")
            self.log("Imported %d song(s)." % done, "good")
            show("Imported %d song(s)%s." % (
                done, ", %d failed" % len(failures) if failures else ""), total)

        def finished(error):
            self.refresh_library()
            if failures:
                messagebox.showerror(
                    "Some songs did not import",
                    "%d failed:\n\n%s" % (len(failures),
                                          "\n".join(failures[:8])))

        self.run_bg("Importing...", work, finished)

    def import_one(self):
        folder = filedialog.askdirectory(
            title="A song folder (notes.mid or notes.chart and audio), "
                  "or a finished Unplugged folder")
        if folder:
            self._import([os.path.normpath(folder)])

    def import_cons(self):
        files = filedialog.askopenfilenames(
            title="Rock Band CON or LIVE files (often without an extension)",
            filetypes=[("All files", "*.*")])
        if not files:
            return
        from rb3ds.conpkg import is_con_file
        bad = [f for f in files if not is_con_file(f)]
        if bad:
            messagebox.showwarning(
                "Not a CON file", "These were skipped:\n" +
                "\n".join(os.path.basename(f) for f in bad[:10]))
        good = [os.path.normpath(f) for f in files if f not in bad]
        if good:
            self._import(good)

    def import_many(self):
        folder = filedialog.askdirectory(
            title="A folder holding song folders or CON files")
        if not folder:
            return
        from rb3ds.cli import find_song_folders
        found = find_song_folders(folder)
        if not found:
            messagebox.showwarning("No songs", "That folder has no song "
                                   "folders (notes.mid or .chart), CON files "
                                   "or finished Unplugged folders.")
            return
        if messagebox.askyesno("Import", "Import %d songs?" % len(found)):
            self._import(found)

    def delete_song(self):
        chosen = self.lib_tree.selection()
        if not chosen:
            return
        if not messagebox.askyesno(
                "Delete", "Delete %d converted song(s)? Your original song "
                "folders are not touched." % len(chosen)):
            return
        library = os.path.abspath(self.library_dir)
        for sid in chosen:
            pkg = self.packages.get(sid)
            if pkg and os.path.abspath(pkg.path).startswith(library + os.sep):
                shutil.rmtree(pkg.path, ignore_errors=True)
        self.refresh_library()
        self.app.settings.save()

    def edit_song(self):
        pkg = self.selected_pkg()
        if not pkg:
            return
        from rb3ds.gui import EditDialog
        from rb3ds.names import GENRES
        genres = self.ds.get("genres") or GENRES

        def saved():
            self.refresh_library()
            self.app.settings.save()

        EditDialog(self, pkg, genres, on_save=saved)

    def open_library(self):
        library = self.library_dir
        if library:
            os.makedirs(library, exist_ok=True)
            os.startfile(library)


    def load_rom_songs(self):
        path = self.base.get()
        result = {}

        def work():
            from rb3ds.rom import RB3Rom
            rom = RB3Rom(path, log=self.log)
            result["retail"] = [[s.idx, "%s - %s" % (s.artist, s.title)]
                                for s in rom.songs()]
            result["genres"] = [name for _, _, name in rom.genres()]
            self.log("The ROM has %d songs." % len(result["retail"]), "good")

        def finished(error):
            if error is None:
                self.ds["retail"] = result["retail"]
                self.ds["genres"] = result["genres"]
                self.app.settings.save()
                self.refresh_slots()

        self.run_bg("Reading the ROM...", work, finished)

    def refresh_slots(self):
        ds = self.ds
        assign = ds.setdefault("assign", {})
        chosen = self.slot_tree.selection()
        self.slot_tree.delete(*self.slot_tree.get_children())
        for n, (idx, name) in enumerate(ds.get("retail") or [], 1):
            pkg = self.packages.get(assign.get(str(idx)))
            custom = ("%s - %s" % (pkg.meta["artist"], pkg.meta["title"])
                      if pkg else "")
            self.slot_tree.insert("", "end", iid=str(idx),
                                  values=(n, name, custom),
                                  tags=("custom",) if pkg else ())
        if chosen and self.slot_tree.exists(chosen[0]):
            self.slot_tree.selection_set(chosen[0])
        self.extra_tree.delete(*self.extra_tree.get_children())
        for sid in ds.setdefault("extras", []):
            pkg = self.packages.get(sid)
            if pkg:
                self.extra_tree.insert("", "end", iid=sid, values=(
                    "%s - %s" % (pkg.meta["artist"], pkg.meta["title"]),))
        if not ds.get("retail"):
            self.stage.config(text="Choose the Rock Band 3 ROM to see its songs.")
        elif not self.busy:
            self.stage.config(text="%d replaced, %d extra" % (
                len(assign), len(ds["extras"])))

    def assign(self):
        pkg = self.selected_pkg()
        slot = self.slot_tree.selection()
        if not pkg:
            return
        if not slot:
            messagebox.showinfo("Pick a song",
                                "Choose the retail song to replace.")
            return
        self.ds["assign"][slot[0]] = pkg.song_id
        self.app.settings.save()
        self.refresh_slots()

    def unassign(self):
        slot = self.slot_tree.selection()
        if slot:
            self.ds["assign"].pop(slot[0], None)
            self.app.settings.save()
            self.refresh_slots()

    def autofill(self):
        ds = self.ds
        used = set(ds["assign"].values()) | set(ds["extras"])
        free = [str(idx) for idx, _ in ds.get("retail") or []
                if str(idx) not in ds["assign"]]
        waiting = [sid for sid in self.lib_tree.get_children()
                   if sid not in used]
        for slot, sid in zip(free, waiting):
            ds["assign"][slot] = sid
        self.app.settings.save()
        self.refresh_slots()

    def add_extra(self):
        pkg = self.selected_pkg()
        if pkg and pkg.song_id not in self.ds["extras"]:
            self.ds["extras"].append(pkg.song_id)
            self.app.settings.save()
            self.refresh_slots()

    def remove_extra(self):
        chosen = self.extra_tree.selection()
        if chosen:
            self.ds["extras"].remove(chosen[0])
            self.app.settings.save()
            self.refresh_slots()


    def build(self):
        self.push()
        base, out = self.base.get(), self.out.get()
        if not base or not os.path.isfile(base):
            messagebox.showinfo("Choose the ROM",
                                "Choose your Rock Band 3 (USA) ROM first.")
            return
        if not out:
            messagebox.showinfo("Choose where to save",
                                "Choose where to write the new ROM.")
            return
        if os.path.normcase(os.path.abspath(base)) == \
                os.path.normcase(os.path.abspath(out)):
            messagebox.showerror("Choose another file",
                                 "The new ROM has to be a different file from "
                                 "the one it is made from.")
            return
        assign = {int(k): self.packages[v]
                  for k, v in self.ds["assign"].items() if v in self.packages}
        extras = [self.packages[v] for v in self.ds["extras"]
                  if v in self.packages]
        if not assign and not extras and not messagebox.askyesno(
                "Nothing assigned",
                "No songs are assigned. Build an unchanged copy?"):
            return
        label = self.label_settings()
        if (label["enabled"] and "Custom" in label["icon_mode"]
                and not os.path.isfile(label["icon_path"])):
            messagebox.showinfo("Choose an icon",
                                "Choose an icon image, or use the original icon.")
            return
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")
        self.book.select(self.build_page)

        def work():
            from rb3ds.rom import RB3Rom
            rom = RB3Rom(base, log=self.log)
            if label["enabled"]:
                rom.set_label(title=label["title"].strip() or None,
                              icon=_icon(rom, label))
            for slot, pkg in sorted(assign.items()):
                rom.apply_package(slot, pkg)
            for pkg in extras:
                rom.add_package(pkg)
            size = rom.save(out)
            if size > 512 * 1048576:
                self.log("The ROM is over 512 MB. Most flashcarts and "
                         "emulators will not load it.", "bad")
            elif size > 256 * 1048576:
                self.log("The ROM is over 256 MB. It works in melonDS, "
                         "DeSmuME and most flashcarts.")
            self.log("Finished. If this setlist differs from your last one, "
                     "back up or delete the old save.", "good")

        def finished(error):
            if error is None:
                messagebox.showinfo("ROM written", out)

        self.run_bg("Building the ROM...", work, finished)


def _icon(rom, label):
    from PIL import Image
    from rb3ds.banner import add_badge, fit_icon
    mode = label["icon_mode"]
    if "Custom" in mode:
        img = fit_icon(Image.open(label["icon_path"]))
    else:
        img = rom.banner().icon()
    if "badge" in mode:
        img = add_badge(img, label["badge"],
                        BADGE_COLORS.get(label["badge_color"]))
    return img
