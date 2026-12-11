import os
import shutil
import threading
import tkinter as tk
import traceback
from tkinter import filedialog, messagebox, ttk

from .common import PAD, PathRow, ScrollFrame, Section, credit, reveal

OMAR = "https://github.com/omar-guuu"
MAODUS = "https://github.com/maodus"
ISO_TYPES = [("PSP disc image", "*.iso *.cso"), ("All files", "*.*")]
TOOL_KEYS = ("python", "at3tool", "mid2rbu", "onyx")
ON, OFF = "\u2611", "\u2610"


class RBUTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=PAD)
        self.app = app
        self.busy = False
        self._loading = False
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        credits = ttk.Frame(self)
        credits.grid(row=0, column=0, sticky="w", pady=(0, 6))
        credit(credits, "omar-guuu", OMAR)
        credit(credits, "maodus", MAODUS)

        book = ttk.Notebook(self)
        book.grid(row=1, column=0, sticky="nsew")
        self.book = book
        setup = ScrollFrame(book)
        songs = ttk.Frame(book, padding=(0, PAD, 0, 0))
        build = ttk.Frame(book, padding=(0, PAD, 0, 0))
        book.add(setup, text="  Setup  ")
        book.add(songs, text="  Songs  ")
        book.add(build, text="  Build  ")
        self.setup_page = setup
        self.songs_page = songs
        self.build_page = build
        self._build_setup(setup.body)
        self._build_songs(songs)
        self._build_build(build)
        self._load()
        self.refresh()


    def _build_setup(self, page):
        page.columnconfigure(0, weight=1)
        where = Section(page, "Songs")
        where.grid(row=0, column=0, sticky="ew", padx=PAD, pady=(PAD, 0))
        self.library = PathRow(
            where, "Converted songs folder", on_change=self.library_changed,
            hint="Where converted songs go. Leave empty to use rbu_library in "
                 "the work folder. Your originals are never touched.")

        game = Section(page, "Your game")
        game.grid(row=1, column=0, sticky="ew", padx=PAD, pady=(PAD, 0))
        self.music = PathRow(
            game, "MUSIC folder", on_change=self.push,
            hint="PSP\\GAME\\ULUS10418\\MUSIC on your memory stick. Leave empty "
                 "to use PPSSPP's.")
        self.iso = PathRow(
            game, "Disc image", kind="open", filetypes=ISO_TYPES,
            on_change=self.push, hint="Rock Band Unplugged (US). Only needed "
            "if you have no official DLC.")

        check = Section(page, "Check")
        check.grid(row=2, column=0, sticky="ew", padx=PAD, pady=(PAD, 0))
        row = ttk.Frame(check)
        row.grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Button(row, text="Check the setup",
                   command=self.check).pack(side="left")
        ttk.Label(row, foreground="#666",
                  text="Set the tools on the Tools page.").pack(side="left",
                                                               padx=PAD)
        self.check_box = tk.Text(page, wrap="word", height=8,
                                 font=("Consolas", 9), background="#1d1f21",
                                 foreground="#d8d8d8", relief="flat",
                                 state="disabled")
        self.check_box.grid(row=3, column=0, sticky="ew", padx=PAD, pady=PAD)
        self.check_box.tag_configure("bad", foreground="#ff8a80")
        self.check_box.tag_configure("good", foreground="#9fd68a")

        cfw = Section(page, "Custom Firmware Settings")
        cfw.grid(row=4, column=0, sticky="ew", padx=PAD, pady=(0, PAD))
        ttk.Label(cfw, foreground="#444", justify="left",
                  text='Set "CPU Clock In Game" to 443(OC) and '
                       '"Use Extra Memory" to MAX.').grid(row=0, column=0,
                                                          sticky="w")

    def _build_songs(self, page):
        self.rows = {}
        self.chosen = {}
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)

        libs = Section(page, "Song folders")
        libs.grid(row=0, column=0, sticky="ew")
        libs.columnconfigure(0, weight=1)
        self.lib_tree = ttk.Treeview(libs, columns=("songs",), show="tree headings",
                                     height=3, selectmode="browse")
        self.lib_tree.heading("#0", text="Folder")
        self.lib_tree.heading("songs", text="Songs")
        self.lib_tree.column("#0", width=520)
        self.lib_tree.column("songs", width=110, stretch=False, anchor="e")
        self.lib_tree.grid(row=0, column=0, columnspan=4, sticky="ew")
        row = ttk.Frame(libs)
        row.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(6, 0))
        ttk.Button(row, text="Add a folder...",
                   command=self.add_folder).pack(side="left")
        ttk.Button(row, text="Remove",
                   command=self.remove_folder).pack(side="left", padx=6)
        self.scan_btn = ttk.Button(row, text="Scan for songs", command=self.scan)
        self.scan_btn.pack(side="left", padx=6)
        self.con_btn = ttk.Button(row, text="Convert CON files...",
                                  command=self.convert_cons)
        self.con_btn.pack(side="left")
        self.scan_note = ttk.Label(row, text="", foreground="#666")
        self.scan_note.pack(side="left", padx=6)

        table = Section(page, "Songs")
        table.grid(row=1, column=0, sticky="nsew", pady=(PAD, 0))
        table.rowconfigure(1, weight=1)
        table.columnconfigure(0, weight=1)
        bar = ttk.Frame(table)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(bar, foreground="#444", wraplength=640, justify="left",
                  text="Clone Hero folders and Rock Band CONs. Tick \"Keep all "
                       "notes\" to skip removing notes that are really close "
                       "together.").pack(side="left")
        ttk.Button(bar, text="All", width=5,
                   command=lambda: self.set_all(True)).pack(side="right")
        ttk.Button(bar, text="None", width=6,
                   command=lambda: self.set_all(False)).pack(side="right", padx=4)
        cols = ("song", "chart", "audio", "density", "state")
        self.tree = ttk.Treeview(table, columns=cols, show="tree headings",
                                 height=8, selectmode="extended")
        for key, title, width in (("#0", "", 34), ("song", "Song", 300),
                                  ("chart", "Chart", 150), ("audio", "Audio", 200),
                                  ("density", "Keep all notes", 100),
                                  ("state", "State", 260)):
            self.tree.heading(key, text=title,
                              command=self.toggle_visible if key == "#0" else "")
            self.tree.column(key, width=width, stretch=(key in ("song", "state")),
                             anchor="center" if key == "density" else "w")
        self.tree.grid(row=1, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        scroll.grid(row=1, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.tag_configure("bad", foreground="#b03a3a")
        self.tree.tag_configure("done", foreground="#2c6e3f")
        self.tree.bind("<Button-1>", self._click)
        self.tree.bind("<space>", lambda e: self.toggle_selected())

        controls = ttk.Frame(page)
        controls.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        convert_btn = ttk.Button(controls, text="Convert the ticked songs",
                                 command=self.convert_ticked)
        convert_btn.pack(side="left")
        self.buttons = [convert_btn, self.con_btn]
        self.count_note = ttk.Label(controls, text="", foreground="#444")
        self.count_note.pack(side="left", padx=PAD)
        self.refresh_folders()
        if self.rbu.get("folders"):
            self.after(200, lambda: self.scan(quiet=True))

    def _build_build(self, page):
        page.columnconfigure(0, weight=1)
        page.rowconfigure(2, weight=1)
        page.rowconfigure(4, weight=1)
        ttk.Label(page, foreground="#444", justify="left", wraplength=900,
                  text="Install copies your songs to the MUSIC folder on your "
                       "memory stick. Official DLC is never touched.").grid(
            row=0, column=0, sticky="w")
        controls = ttk.Frame(page)
        controls.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        self.progress = ttk.Progressbar(controls, mode="indeterminate",
                                        length=180)
        self.progress.pack(side="left")
        self.stage = ttk.Label(controls, text="", foreground="#444")
        self.stage.pack(side="left", padx=PAD)
        ttk.Button(controls, text="Open out\\MUSIC",
                   command=self.open_out).pack(side="right")
        self.install_btn = ttk.Button(controls, text="Install to the memory stick",
                                      command=self.install)
        self.install_btn.pack(side="right", padx=6)
        self.buttons.append(self.install_btn)

        lib = ttk.LabelFrame(page, text=" Converted songs ", padding=6)
        lib.grid(row=2, column=0, sticky="nsew", pady=(6, 0))
        lib.rowconfigure(0, weight=1)
        lib.columnconfigure(0, weight=1)
        cols = ("folder", "title", "artist", "status")
        self.done_tree = ttk.Treeview(lib, columns=cols, show="headings",
                                      selectmode="extended", height=6)
        for col, width, text in zip(cols, (130, 220, 180, 90),
                                    ("Folder", "Title", "Artist", "Status")):
            self.done_tree.heading(col, text=text)
            self.done_tree.column(col, width=width, anchor="w")
        self.done_tree.tag_configure("failed", foreground="#b03a3a")
        self.done_tree.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(lib, orient="vertical", command=self.done_tree.yview)
        bar.grid(row=0, column=1, sticky="ns")
        self.done_tree.configure(yscrollcommand=bar.set)

        ttk.Label(page, text="Log").grid(row=3, column=0, sticky="w", pady=(6, 0))
        self.log_box = tk.Text(page, wrap="word", height=8,
                               font=("Consolas", 9), background="#1d1f21",
                               foreground="#d8d8d8", relief="flat",
                               state="disabled")
        self.log_box.grid(row=4, column=0, sticky="nsew", pady=(2, 0))
        self.log_box.tag_configure("bad", foreground="#ff8a80")
        self.log_box.tag_configure("good", foreground="#9fd68a")
        self.log_box.tag_configure("step", foreground="#8ab4f8")
        self.log_box.tag_configure("warn", foreground="#ffd27a")


    @property
    def rbu(self):
        return self.app.settings.rbu

    @property
    def library_dir(self):
        chosen = self.rbu.get("library")
        if chosen:
            return chosen
        work = self.app.settings.work
        return os.path.join(work, "rbu_library") if work else ""

    def _rows(self):
        return {"library": self.library, "music": self.music, "iso": self.iso}

    def _load(self):
        self._loading = True
        for key, row in self._rows().items():
            row.set(self.rbu.get(key))
        self._loading = False

    def push(self):
        if self._loading:
            return
        for key, row in self._rows().items():
            self.rbu[key] = row.get()
        self.app.settings.save()

    def library_changed(self):
        if self._loading:
            return
        self.push()
        self.refresh()

    def config(self):
        cfg = dict(self.rbu)
        tools = self.app.settings.tools
        cfg.update({k: tools.get(k, "") for k in TOOL_KEYS})
        return cfg

    def node_path(self):
        return self.app.settings.tools.get("node") or shutil.which("node") or ""


    def log(self, message, tag=None):
        self.app.post("call", lambda: self._write(self.log_box, str(message), tag))

    @staticmethod
    def _write(box, text, tag=None):
        box.configure(state="normal")
        box.insert("end", text.rstrip() + "\n", tag or ())
        box.see("end")
        box.configure(state="disabled")

    def run_bg(self, label, fn, done=None):
        if self.busy:
            messagebox.showinfo("Busy", "Wait for the current conversion to finish.")
            return
        self.busy = True
        self.stage.config(text=label)
        self.progress.start(12)
        for button in self.buttons:
            button.state(["disabled"])
        self.book.select(self.build_page)
        ffmpeg = self.app.settings.tools.get("ffmpeg")

        def work():
            error, result = None, None
            try:
                from rb3ds import audio
                audio.FFMPEG = ffmpeg
                result = fn()
            except Exception as exc:
                error = exc
                self.log("ERROR: %s" % exc, "bad")
                self.log(traceback.format_exc(), "bad")
            self.app.post("call", lambda: self._finished(error, result, done))

        threading.Thread(target=work, daemon=True).start()

    def _finished(self, error, result, done):
        self.busy = False
        self.progress.stop()
        for button in self.buttons:
            button.state(["!disabled"])
        self.stage.config(text="" if error is None else "Failed, see the log.")
        self.refresh()
        if done and error is None:
            done(result)


    def check(self):
        library = self.library_dir
        if not library:
            messagebox.showinfo("Song folder", "Choose a song folder first.")
            return
        box = self.check_box
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.configure(state="disabled")
        self._write(box, "Checking...")
        cfg, node = self.config(), self.node_path()

        def work():
            from rbu import convert
            try:
                checks = convert.check(library, cfg, node)
                lines = [("%-9s %s  %s" % (k, "ok " if ok else "NO ", detail),
                          "good" if ok else "bad")
                         for k, (ok, detail) in checks.items()]
            except Exception as exc:
                lines = [(str(exc), "bad")]

            def show():
                box.configure(state="normal")
                box.delete("1.0", "end")
                box.configure(state="disabled")
                for text, tag in lines:
                    self._write(box, text, tag)
            self.app.post("call", show)

        threading.Thread(target=work, daemon=True).start()


    def _start(self, sources, picked):
        library = self.library_dir
        if not library:
            messagebox.showinfo("Song folder", "Choose a song folder on Setup first.")
            self.book.select(self.setup_page)
            return
        cfg, node = self.config(), self.node_path()
        full = set(self.rbu.get("full_density", []))

        def job():
            from rbu import convert
            found = sources if sources is not None else convert.find_sources(picked)
            if not found:
                self.log("Nothing to convert in %s (no notes.mid folders or CON files)."
                         % picked, "bad")
                return [], []
            self.log("Converting %d source(s)." % len(found))
            return convert.convert(library, cfg, node, found, self.log, full)

        def done(result):
            built, failed = result
            text = "%d converted, %d failed." % (len(built), len(failed))
            self.log(text, "good" if not failed else "bad")
            self.stage.config(text=text)
            if built:
                self.log("Use Install to the memory stick to copy them and "
                         "ZZCUSTOMDB to the MUSIC folder set on Setup.")

        self.run_bg("Converting...", job, done)

    def convert_ticked(self):
        ticked = [s for s, row in self.rows.items()
                  if row["ok"] and self.chosen.get(s)]
        if not ticked:
            messagebox.showinfo("Nothing ticked",
                                "Scan a song folder and tick the songs to convert.")
            return
        sources = [s for s in ticked if self.rows[s]["state"] != "converted"]
        if not sources:
            messagebox.showinfo("Already converted",
                                "All %d ticked songs are already converted. Install them "
                                "from the Build page." % len(ticked))
            return
        self._start(sources, None)

    def ticked_folders(self):
        from rbu import convert
        out = []
        for song in convert.library_songs(self.library_dir) if self.library_dir else []:
            if song["status"] != "converted":
                continue
            key = song["source"]
            for source, row in self.rows.items():
                if row["ok"] and self.chosen.get(source) and (key == source or key.startswith(source + "|")):
                    out.append(song["folder"])
                    break
        return out

    def convert_cons(self):
        picked = filedialog.askopenfilenames(title="Rock Band CON files")
        if picked:
            self._start([os.path.normpath(p) for p in picked], picked[0])

    def install(self):
        from rbu import convert
        library, music = self.library_dir, self.rbu.get("music", "")
        if not music:
            messagebox.showinfo("MUSIC folder", "Set the MUSIC folder on Setup first "
                                "(for a PSP: F:\\PSP\\GAME\\ULUS10418\\MUSIC).")
            self.book.select(self.setup_page)
            return
        folders = self.ticked_folders()
        if not folders:
            messagebox.showinfo("Nothing to install", "No ticked song is converted yet. "
                                "Tick songs on the Songs page and convert them first.")
            self.book.select(self.songs_page)
            return
        if not messagebox.askyesno(
                "Install", "Copy the %d ticked song(s) and a song list of just those to\n%s?"
                "\n\nSong folders with the same names, and ZZCUSTOMDB, are replaced. "
                "Unticked songs are left out of the song list. Nothing else is touched."
                % (len(folders), music)):
            return
        node = self.node_path()
        cfg = self.config()

        def job():
            convert.prepare_tools(library)
            convert.write_settings(library, cfg)
            convert.stage_db(library, node, folders, self.log)
            convert.install(library, node, music, folders, self.log)
            return len(folders)

        def done(count):
            self.stage.config(text="Installed %d song(s)." % count)
            self.log("Installed %d song(s) and ZZCUSTOMDB to %s." % (count, music), "good")

        self.run_bg("Installing...", job, done)


    def refresh_folders(self):
        counts = {}
        for row in self.rows.values():
            for folder in self.rbu.get("folders", []):
                if os.path.normcase(row["source"]).startswith(os.path.normcase(folder)):
                    counts[folder] = counts.get(folder, 0) + 1
        self.lib_tree.delete(*self.lib_tree.get_children())
        for folder in self.rbu.get("folders", []):
            self.lib_tree.insert("", "end", iid=folder, text=folder,
                                 values=(counts.get(folder, "not scanned"),))

    def add_folder(self):
        picked = filedialog.askdirectory(title="Choose a folder of songs")
        if not picked:
            return
        picked = os.path.normpath(picked)
        folders = self.rbu.setdefault("folders", [])
        if picked not in folders:
            folders.append(picked)
            self.app.settings.save()
        self.scan()

    def remove_folder(self):
        folder = self.lib_tree.focus()
        if not folder:
            return
        self.rbu["folders"] = [f for f in self.rbu.get("folders", []) if f != folder]
        self.app.settings.save()
        key = os.path.normcase(folder)
        self.rows = {s: r for s, r in self.rows.items()
                     if not os.path.normcase(s).startswith(key)}
        self.redraw()

    def scan(self, quiet=False):
        folders = list(self.rbu.get("folders", []))
        if not folders:
            if not quiet:
                messagebox.showinfo("No song folders", "Add a folder of songs first.")
            return
        if "disabled" in self.scan_btn.state():
            return
        self.scan_btn.state(["disabled"])
        self.scan_note.config(text="Scanning...")
        library, ffmpeg = self.library_dir, self.app.settings.tools.get("ffmpeg")

        def work():
            try:
                from rb3ds import audio
                from rbu import convert
                audio.FFMPEG = ffmpeg
                rows, error = convert.scan(folders, library), None
            except Exception as exc:
                rows, error = [], str(exc)
            self.app.post("call", lambda: self._scanned(rows, error))

        threading.Thread(target=work, daemon=True).start()

    def _scanned(self, rows, error):
        self.scan_btn.state(["!disabled"])
        if error:
            self.scan_note.config(text="")
            messagebox.showerror("Could not scan", error)
            return
        self.rows = {r["source"]: r for r in rows}
        for r in rows:
            self.chosen.setdefault(r["source"], r["ok"] and not r.get("replaces")
                                   and not r.get("duplicate_of"))
        usable = sum(1 for r in rows if r["ok"])
        self.scan_note.config(text="%d songs, %d can't be converted"
                              % (usable, len(rows) - usable))
        self.redraw()

    def redraw(self):
        self.tree.delete(*self.tree.get_children())
        full = set(self.rbu.get("full_density", []))
        for source, row in sorted(self.rows.items(), key=lambda x: x[1]["label"].lower()):
            density = ""
            if row["ok"]:
                density = ON if source in full else OFF
                state = {"converted": "converted", "not built": "converted, not built",
                         "failed": "failed last time"}.get(row["state"], "ready")
                if row.get("replaces"):
                    state = "ready; replaces the %s in the library" % row["replaces"]
                if row.get("duplicate_of"):
                    state = "same folder name as %s" % row["duplicate_of"]
                tags = ("done",) if row["state"] == "converted" else ()
                tick = ON if self.chosen.get(source) else OFF
            else:
                state, tags, tick = "can't convert: " + row["reason"], ("bad",), ""
            self.tree.insert("", "end", iid=source, text=tick,
                             values=(row["label"], row["chart"], row["audio"], density, state),
                             tags=tags)
        self.refresh_folders()
        self.update_count()

    def update_count(self):
        ticked = sum(1 for s, r in self.rows.items() if r["ok"] and self.chosen.get(s))
        self.count_note.config(text="%d ticked" % ticked if self.rows else "")

    def _set(self, sources, value):
        for source in sources:
            if source in self.rows and self.rows[source]["ok"]:
                self.chosen[source] = value
                self.tree.item(source, text=ON if value else OFF)
        self.update_count()

    def _click(self, event):
        region = self.tree.identify_region(event.x, event.y)
        source = self.tree.identify_row(event.y)
        if region == "cell" and source and self.tree.identify_column(event.x) == "#4":
            self.toggle_density(source)
            return "break"
        if region != "tree":
            return
        if source:
            self._set([source], not self.chosen.get(source))
            return "break"

    def toggle_density(self, source):
        if source not in self.rows or not self.rows[source]["ok"]:
            return
        full = self.rbu.setdefault("full_density", [])
        if source in full:
            full.remove(source)
        else:
            full.append(source)
        self.app.settings.save()
        values = list(self.tree.item(source, "values"))
        values[3] = ON if source in full else OFF
        self.tree.item(source, values=values)

    def toggle_selected(self):
        for source in self.tree.selection():
            self._set([source], not self.chosen.get(source))

    def toggle_visible(self):
        usable = [s for s, r in self.rows.items() if r["ok"]]
        self._set(usable, not all(self.chosen.get(s) for s in usable))

    def set_all(self, value):
        self._set(list(self.rows), value)


    def refresh(self):
        from rbu import convert
        self.done_tree.delete(*self.done_tree.get_children())
        library = self.library_dir
        if not library:
            return
        songs = convert.library_songs(library)
        for song in songs:
            self.done_tree.insert("", "end", values=(song["folder"], song["title"],
                                                     song["artist"], song["status"]),
                                  tags=("failed",) if song["status"] == "failed" else ())
        if self.rows:
            done = {s["source"]: s["status"] for s in songs}
            for source, row in self.rows.items():
                if row["ok"]:
                    keys = [k for k in done if k == source or k.startswith(source + "|")]
                    if keys:
                        states = [done[k] for k in keys]
                        row["state"] = ("failed" if "failed" in states else
                                        "not built" if "not built" in states else
                                        "converted")
            self.redraw()

    def open_out(self):
        library = self.library_dir
        out = os.path.join(library, "out", "MUSIC") if library else ""
        if out and os.path.isdir(out):
            reveal(out)
        elif library and os.path.isdir(library):
            reveal(library)
        else:
            messagebox.showinfo("Nothing yet", "No song has been converted yet.")
