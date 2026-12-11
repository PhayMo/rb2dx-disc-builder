import os
import sys
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, simpledialog, ttk

from ..settings import SettingsError
from .common import PAD, PathRow, ScrollFrame, Section, credit

SQUIDIDLY = "https://github.com/Squididly"


def _project_root():
    here = os.path.dirname(os.path.abspath(__file__))
    starts = [
        os.path.abspath(os.path.join(here, "..", "..", "..")),
        os.path.abspath(os.path.join(here, "..", "..")),
    ]
    if getattr(sys, "frozen", False):
        starts.insert(0, os.path.dirname(sys.executable))
    seen = set()
    for start in starts:
        current = start
        for _ in range(6):
            if current in seen:
                break
            seen.add(current)
            if os.path.isdir(os.path.join(current, "ampbuilder", "amp")):
                return current
            parent = os.path.dirname(current)
            if parent == current:
                break
            current = parent
    return starts[0]


ROOT = _project_root()
AMP = os.path.join(ROOT, "ampbuilder")
if os.path.isdir(AMP) and AMP not in sys.path:
    sys.path.insert(0, AMP)

from amp import clone, make, slots
from amp.config import TUNNEL_SCALE as DEFAULT_SPEED
from amp.source import Source


def _number(value):
    return ("%.3f" % value).rstrip("0").rstrip(".")


def _defaults():
    base = os.path.join(ROOT, "amplitude", "work", "base")
    work = os.path.join(ROOT, "amplitude", "work", "ff")
    iso = os.path.join(ROOT, "amplitude", "work", "amplitude-custom.iso")
    if not os.path.isfile(os.path.join(base, "GEN", "MAIN.ARK")):
        base = ""
    return base, work, iso


def _custom_name(folder):
    if not folder:
        return ""
    if not os.path.isdir(folder):
        return "missing"
    if clone.is_chart(folder):
        info = clone.read_ini(folder)
        name = info.get("name") or os.path.basename(os.path.normpath(folder))
        artist = info.get("artist") or ""
        return "%s - %s" % (artist, name) if artist else name
    try:
        source = Source(folder)
    except (OSError, ValueError):
        return os.path.basename(os.path.normpath(folder))
    title = source.title or os.path.basename(os.path.normpath(folder))
    return "%s - %s" % (source.artist, title) if source.artist else title


class AmplitudeTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=PAD)
        self.app = app
        self.running = False
        self.scanning = False
        self._loading = False
        self.cancel = threading.Event()
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        credits = ttk.Frame(self)
        credits.grid(row=0, column=0, sticky="w", pady=(0, 6))
        credit(credits, "carter", SQUIDIDLY)
        self.book = ttk.Notebook(self)
        self.book.grid(row=1, column=0, sticky="nsew")
        setup = ScrollFrame(self.book)
        songs_page = ScrollFrame(self.book)
        self.build_page = ttk.Frame(self.book, padding=(0, PAD, 0, 0))
        self.book.add(setup, text="  Setup  ")
        self.book.add(songs_page, text="  Songs  ")
        self.book.add(self.build_page, text="  Build  ")
        page = setup.body
        page.columnconfigure(0, weight=1)

        files = Section(page, "Disc")
        files.grid(row=0, column=0, sticky="ew")
        self.base = PathRow(
            files, "Amplitude", hint="The extracted disc folder (has "
            "SYSTEM.CNF and GEN\\MAIN.ARK).", on_change=self.push)
        self.work = PathRow(files, "Work folder", on_change=self.push)
        self.iso = PathRow(files, "Save the ISO as", kind="file",
                           on_change=self.push)
        self.unlock = tk.BooleanVar(value=False)
        files.add_row("", ttk.Checkbutton(
            files, text="Unlock all songs", variable=self.unlock,
            command=self.push), hint=(
                "Or leave it off and enter the code in game: Square, Circle, "
                "Square, Circle, Up, Right, Left, Down, Down, Right, Left, Up. "
                "You'll hear a sound if it worked."))

        page = songs_page.body
        page.columnconfigure(0, weight=1)
        songs = Section(page, "Songs")
        songs.grid(row=1, column=0, sticky="nsew")
        songs.rowconfigure(2, weight=1)
        songs.columnconfigure(0, weight=1)
        note = ttk.Label(
            songs, foreground="#666", justify="left", wraplength=720,
            text="Assign Amplitude 2016 songs (folders with a .moggsong, .mogg "
                 "and .mid). Empty slots keep the original song.")
        note.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 2))
        customs = "https://github.com/hmxmilohax/amp-2016-customs"
        link = tk.Label(
            songs, text="Amplitude 2016 customs repository",
            fg="#1a5fb4", cursor="hand2",
            font=("TkDefaultFont", 9, "underline"))
        link.grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 6))
        link.bind("<Button-1>", lambda e: webbrowser.open(customs))

        cols = ("artist", "custom", "speed")
        self.tree = ttk.Treeview(songs, columns=cols, show="tree headings",
                                 selectmode="browse", height=8)
        self.tree.heading("#0", text="Song")
        self.tree.heading("artist", text="Artist")
        self.tree.heading("custom", text="Replaced with")
        self.tree.heading("speed", text="Track speed")
        self.tree.column("#0", width=220, stretch=False)
        self.tree.column("artist", width=180, stretch=False)
        self.tree.column("custom", width=420)
        self.tree.column("speed", width=90, stretch=False, anchor="center")
        self.tree.grid(row=2, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(songs, orient="vertical", command=self.tree.yview)
        scroll.grid(row=2, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.tag_configure("arena", font=("TkDefaultFont", 9, "bold"))
        self.tree.bind("<Double-1>", lambda e: self.assign())
        self._scan_kind = "song"

        buttons = ttk.Frame(songs)
        buttons.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Button(buttons, text="Assign a song...",
                   command=self.assign).pack(side="left")
        self.auto_btn = ttk.Button(buttons, text="Assign a folder...",
                                   command=self.auto_assign)
        self.auto_btn.pack(side="left", padx=6)
        ttk.Button(buttons, text="Clear",
                   command=self.clear).pack(side="left", padx=6)
        ttk.Button(buttons, text="Track speed...",
                   command=self.set_speed).pack(side="left", padx=6)
        ttk.Label(buttons, foreground="#666",
                  text="Lower is faster. %s suits most songs."
                  % _number(DEFAULT_SPEED)).pack(side="left", padx=6)
        trial = tk.Frame(songs, highlightbackground="#6e6e6e",
                         highlightthickness=1, padx=10, pady=8)
        trial.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(14, 2))
        ttk.Label(trial, text="Experimental full band charts",
                  font=("TkDefaultFont", 9, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(
            trial, foreground="#666",
            text="Needs separate audio for each instrument."
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 8))
        ttk.Button(trial, text="Assign a full band chart...",
                   command=self.assign_chart).grid(row=2, column=0, sticky="w")
        self.chart_btn = ttk.Button(
            trial, text="Auto assign full band charts...",
            command=self.auto_charts)
        self.chart_btn.grid(row=2, column=1, sticky="w", padx=(6, 0))

        found = Section(page, "Find valid full band charts")
        found.grid(row=2, column=0, sticky="nsew", pady=(PAD, 0))
        found.columnconfigure(1, weight=1)
        self.library = PathRow(
            found, "Folder", hint="Searches this folder and its subfolders "
            "for charts with notes.mid, song.ini and separate audio for each "
            "instrument.",
            on_change=self.push)
        tools = ttk.Frame(found)
        tools.grid(row=found._row, column=0, columnspan=3, sticky="ew",
                   pady=(4, 0))
        found._row += 1
        self.scan_btn = ttk.Button(tools, text="Search", command=self.search)
        self.scan_btn.pack(side="left")
        ttk.Button(tools, text="Copy path",
                   command=self.copy_found).pack(side="left", padx=6)
        self.scan_status = ttk.Label(tools, text="", foreground="#444")
        self.scan_status.pack(side="left", padx=6)

        self.hits = ttk.Treeview(found, columns=("path",), show="tree headings",
                                 selectmode="browse", height=6)
        self.hits.heading("#0", text="Chart")
        self.hits.heading("path", text="Path")
        self.hits.column("#0", width=240, stretch=False)
        self.hits.column("path", width=640)
        self.hits.grid(row=found._row, column=0, columnspan=2, sticky="nsew")
        found.rowconfigure(found._row, weight=1)
        hit_scroll = ttk.Scrollbar(found, orient="vertical",
                                   command=self.hits.yview)
        hit_scroll.grid(row=found._row, column=2, sticky="ns")
        self.hits.configure(yscrollcommand=hit_scroll.set)
        self.hits.bind("<Double-1>", lambda e: self.copy_found())

        page = self.build_page
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)
        controls = ttk.Frame(page)
        controls.grid(row=0, column=0, sticky="ew")
        self.build_btn = ttk.Button(controls, text="Build the disc",
                                    command=self.go)
        self.build_btn.pack(side="left")
        self.stop_btn = ttk.Button(controls, text="Stop", command=self.halt,
                                   state="disabled")
        self.stop_btn.pack(side="left", padx=6)
        self.stage = ttk.Label(controls, text="", foreground="#444")
        self.stage.pack(side="left", padx=6)

        box = ttk.LabelFrame(page, text=" Log ", padding=6)
        box.grid(row=1, column=0, sticky="nsew", pady=(PAD, 0))
        box.rowconfigure(0, weight=1)
        box.columnconfigure(0, weight=1)
        self.log = tk.Text(box, wrap="none", height=8, font=("Consolas", 9),
                           background="#1d1f21", foreground="#d8d8d8",
                           insertbackground="#d8d8d8", relief="flat")
        self.log.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(box, orient="vertical", command=self.log.yview)
        bar.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=bar.set, state="disabled")
        self.log.tag_configure("bad", foreground="#ff8a80")
        self.log.tag_configure("good", foreground="#9fd68a")

        self._load()
        self.redraw()


    def _load(self):
        s = self.app.settings
        base, work, iso = _defaults()
        library = os.path.join(ROOT, "test charts")
        if not os.path.isdir(library):
            library = ""
        self._loading = True
        self.unlock.set(bool(s.amp_unlock))
        self.library.set(s.amp_library or library)
        self.base.set(s.amp_base or base)
        self.work.set(s.amp_work or work)
        self.iso.set(s.amp_iso or iso)
        self._loading = False

    def push(self):
        if self._loading:
            return
        s = self.app.settings
        s.amp_base = self.base.get()
        s.amp_work = self.work.get()
        s.amp_iso = self.iso.get()
        s.amp_unlock = bool(self.unlock.get())
        s.amp_library = self.library.get()
        s.save()

    def redraw(self):
        chosen = self.app.settings.amp_songs
        existing = self.tree.get_children()
        opened = {iid for iid in existing if self.tree.item(iid, "open")}
        y = self.tree.yview() if existing else ()
        self.tree.delete(*existing)
        for arena, names in slots.ARENAS:
            parent = self.tree.insert(
                "", "end", iid="arena:" + arena, text=arena, tags=("arena",),
                open=not existing or ("arena:" + arena) in opened)
            for slot in names:
                title, artist = slots.RETAIL[slot]
                label = _custom_name(chosen.get(slot, ""))
                speed = ""
                if chosen.get(slot):
                    speed = _number(self.app.settings.amp_speeds.get(
                        slot, DEFAULT_SPEED))
                self.tree.insert(parent, "end", iid=slot, text=title,
                                 values=(artist, label, speed))
        for iid in opened:
            if self.tree.exists(iid):
                self.tree.item(iid, open=True)
        if y:
            self.tree.yview_moveto(y[0])

    def _slot(self):
        iid = self.tree.focus()
        if not iid or iid.startswith("arena:"):
            messagebox.showinfo("Pick a song",
                                "Choose one of the 25 songs, then assign one.")
            return None
        return iid

    def _keep(self, slot, folder):
        self.app.settings.amp_songs[slot] = folder
        self.app.settings.save()
        self.stage.config(text="")
        self.redraw()
        self.tree.selection_set(slot)
        self.tree.focus(slot)

    def assign(self):
        slot = self._slot()
        if not slot:
            return
        picked = filedialog.askdirectory(
            title="Choose an Amplitude 2016 song")
        if not picked:
            return
        picked = os.path.normpath(picked)
        self.stage.config(text="Checking the song...")
        self.update_idletasks()
        why = make.problem(picked)
        if why:
            self.stage.config(text="")
            messagebox.showerror("Not an Amplitude 2016 song", why)
            return
        self._keep(slot, picked)

    def assign_chart(self):
        slot = self._slot()
        if not slot:
            return
        picked = filedialog.askdirectory(title="Choose a chart with stems")
        if not picked:
            return
        picked = os.path.normpath(picked)
        self.stage.config(text="Checking the stems...")
        self.update_idletasks()
        try:
            clone.require_stems(picked)
        except ValueError as err:
            self.stage.config(text="")
            messagebox.showerror("Not a stemmed chart", str(err))
            return
        self._keep(slot, picked)

    def clear(self):
        slot = self._slot()
        if not slot:
            return
        self.app.settings.amp_songs.pop(slot, None)
        self.app.settings.amp_pictures.pop(slot, None)
        self.app.settings.amp_speeds.pop(slot, None)
        self.app.settings.save()
        self.redraw()

    def set_speed(self):
        slot = self._slot()
        if not slot:
            return
        if not self.app.settings.amp_songs.get(slot):
            messagebox.showinfo("Assign a song first",
                                "Track speed applies to a replaced song.")
            return
        now = self.app.settings.amp_speeds.get(slot, DEFAULT_SPEED)
        picked = simpledialog.askfloat(
            "Track speed",
            "Track speed for %s (lower is faster, %s by default):"
            % (slots.RETAIL[slot][0], _number(DEFAULT_SPEED)),
            initialvalue=now, minvalue=0.1, maxvalue=5.0, parent=self)
        if picked is None:
            return
        if abs(picked - DEFAULT_SPEED) < 1e-9:
            self.app.settings.amp_speeds.pop(slot, None)
        else:
            self.app.settings.amp_speeds[slot] = round(picked, 3)
        self.app.settings.save()
        self.redraw()
        self.tree.selection_set(slot)
        self.tree.focus(slot)

    def _scan(self, folder, kind, status):
        if self.scanning:
            return
        self._scan_kind = kind
        self.scanning = True
        self.scan_btn.state(["disabled"])
        self.auto_btn.state(["disabled"])
        self.chart_btn.state(["disabled"])
        self.stage.config(text=status)
        self.hits.delete(*self.hits.get_children())
        post = self.app.post

        def run():
            try:
                paths = (make.find_songs(folder) if kind == "song"
                         else clone.find_charts(folder))
            except Exception as exc:
                post("amp_scan_failed", str(exc))
                return
            post("amp_auto", paths)

        threading.Thread(target=run, daemon=True).start()

    def auto_assign(self):
        start = self.library.get()
        picked = filedialog.askdirectory(
            title="Folder of Amplitude 2016 songs",
            initialdir=start or None)
        if not picked:
            return
        picked = os.path.normpath(picked)
        self.library.set(picked)
        self._scan(picked, "song", "Searching for songs...")

    def auto_charts(self):
        start = self.library.get()
        picked = filedialog.askdirectory(
            title="Folder of full band charts",
            initialdir=start or None)
        if not picked:
            return
        self._scan(os.path.normpath(picked), "chart",
                   "Searching for charts...")

    def show_auto(self, paths):
        self.show_found(paths)
        if not paths:
            self.stage.config(text="")
            if self._scan_kind == "chart":
                messagebox.showinfo(
                    "No songs",
                    "That folder has no songs with separate stems.")
            else:
                messagebox.showinfo(
                    "No songs",
                    "That folder has no Amplitude 2016 songs the builder can use.")
            return
        already = sum(1 for slot in slots.SONGS
                      if self.app.settings.amp_songs.get(slot))
        mapping, extra = slots.fill_open(paths, self.app.settings.amp_songs)
        self.app.settings.amp_songs = mapping
        self.app.settings.save()
        self.redraw()
        added = len(mapping) - already
        if not added and already:
            text = ("Every song already has something assigned. "
                    "Clear a slot to add more.")
        elif extra:
            text = ("Assigned %d into open slots. %d more in that folder "
                    "were left out." % (added, extra))
        elif already:
            text = ("Assigned %d into open slots. "
                    "The songs already in the list stayed." % added)
        elif added == len(slots.SONGS):
            text = "Assigned all 25 songs."
        else:
            text = ("Assigned %d songs. The other %d stay as they shipped."
                    % (added, len(slots.SONGS) - added))
        self.stage.config(text=text)
        messagebox.showinfo("Songs assigned", text)


    def search(self):
        folder = self.library.get()
        if not folder or not os.path.isdir(folder):
            messagebox.showinfo("Choose a folder",
                                "Point at the folder to search.")
            return
        if self.scanning:
            return
        self.push()
        self._scan_kind = "chart"
        self.scanning = True
        self.scan_btn.state(["disabled"])
        self.auto_btn.state(["disabled"])
        self.chart_btn.state(["disabled"])
        self.scan_status.config(text="Searching for full band charts...")
        self.hits.delete(*self.hits.get_children())
        post = self.app.post

        def run():
            try:
                paths = clone.find_charts(folder)
            except Exception as exc:
                post("amp_scan_failed", str(exc))
                return
            post("amp_found", paths)

        threading.Thread(target=run, daemon=True).start()

    def show_found(self, paths):
        self.scanning = False
        self.scan_btn.state(["!disabled"])
        self.auto_btn.state(["!disabled"])
        self.chart_btn.state(["!disabled"])
        self.hits.delete(*self.hits.get_children())
        for path in paths:
            self.hits.insert("", "end", text=_custom_name(path),
                             values=(path,))
        if paths:
            noun = "chart" if self._scan_kind == "chart" else "song"
            self.scan_status.config(
                text="%d %s%s" % (len(paths), noun,
                                  "" if len(paths) == 1 else "s"))
        elif self._scan_kind == "chart":
            self.scan_status.config(
                text="No valid full band charts in that folder.")
        else:
            self.scan_status.config(
                text="No Amplitude 2016 songs in that folder.")

    def scan_failed(self, message):
        self.scanning = False
        self.scan_btn.state(["!disabled"])
        self.auto_btn.state(["!disabled"])
        self.chart_btn.state(["!disabled"])
        self.stage.config(text="")
        self.scan_status.config(text="")
        messagebox.showerror("Could not search", message)

    def copy_found(self):
        iid = self.hits.focus()
        if not iid:
            messagebox.showinfo("Pick a song",
                                "Choose one of the songs that were found.")
            return
        path = self.hits.item(iid, "values")[0]
        self.clipboard_clear()
        self.clipboard_append(path)
        self.scan_status.config(text="Copied the path.")


    def write(self, text, tag=None):
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n", tag or ())
        self.log.see("end")
        self.log.configure(state="disabled")

    def go(self):
        if self.running or self.app.build_tab.pipeline is not None:
            messagebox.showinfo("A build is already running",
                                "Wait for it to finish, or stop it, first.")
            return
        s = self.app.settings
        if not s.amp_base or not s.amp_work or not s.amp_iso:
            messagebox.showinfo("Choose the paths",
                                "Set the Amplitude disc, the work folder and "
                                "where to save the ISO.")
            return
        assignments = [(slot, folder) for slot, folder in s.amp_songs.items()
                       if slot in slots.SONGS and folder]
        if not assignments:
            messagebox.showinfo("No charts assigned",
                                "Assign at least one chart. Empty songs stay "
                                "the ones the disc came with.")
            return
        try:
            ffmpeg = s.tool("ffmpeg")
            onyx = s.tool("onyx")
        except SettingsError as exc:
            messagebox.showinfo(
                "Set up the tools",
                "%s\n\nAmplitude needs FFmpeg and Onyx. On the Tools page, "
                "use Download what's missing." % exc)
            return
        self.push()
        self.running = True
        self.cancel.clear()
        self.build_btn.state(["disabled"])
        self.stop_btn.state(["!disabled"])
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self.stage.config(text="Building...")
        self.app.select_tab(self.build_page)

        post = self.app.post
        base, work, out = s.amp_base, s.amp_work, s.amp_iso
        speeds = dict(s.amp_speeds)

        def run():
            try:
                from amp import bins
                bins.use(ffmpeg, onyx)
                import build as ampbuild
                ampbuild.build_disc(
                    base, assignments, out, work,
                    log=lambda line: post("amp_log", line),
                    cancel=self.cancel.is_set,
                    unlock=s.amp_unlock, speeds=speeds)
            except Exception as exc:
                post("amp_failed", str(exc))
                return
            post("amp_done", out)

        threading.Thread(target=run, daemon=True).start()

    def halt(self):
        if self.running:
            self.cancel.set()
            self.stage.config(text="Stopping after the current song...")

    def finished(self, ok):
        self.running = False
        self.build_btn.state(["!disabled"])
        self.stop_btn.state(["disabled"])
        self.stage.config(text="Ready." if ok else "Stopped.")
