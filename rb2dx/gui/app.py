import os
import queue
import tkinter as tk
from tkinter import messagebox, ttk

from .. import plan as planner, pipeline, settings as settings_mod, tools
from ..settings import Settings
from .amplitude_tab import AmplitudeTab
from .build_tab import BuildTab
from .ds_tab import DSTab
from .modifiers_tab import ModifiersTab
from .common import PAD, credit
from .rbu_tab import RBUTab
from .results_tab import ResultsTab
from .setup_tab import SetupTab
from .songs_tab import SongsTab
from .tools_tab import ToolsTab

TITLE = "Underrated Harmonix Custom Song Builders by PhayMo"
LLYSIX = "https://github.com/LlysiX"
ICON = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "icon.ico")


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(TITLE)
        try:
            self.iconbitmap(default=ICON)
        except tk.TclError:
            pass
        width = min(1180, self.winfo_screenwidth() - 60)
        height = min(880, self.winfo_screenheight() - 120)
        self.geometry("%dx%d" % (width, height))
        self.minsize(min(940, width), min(600, height))
        try:
            ttk.Style().theme_use("vista")
        except tk.TclError:
            pass

        self.settings = Settings.load()
        if not self.settings.work:
            suggested = settings_mod.suggest()
            self.settings.work = suggested.work
            self.settings.tmp = suggested.tmp
            self.settings.out_iso = suggested.out_iso
        self.events = queue.Queue()
        self.built_state = {}

        self.status = ttk.Label(self, text="", anchor="w", foreground="#444")
        self.status.pack(side="bottom", fill="x", padx=PAD, pady=(4, 6))

        self.book = ttk.Notebook(self)
        self.book.pack(fill="both", expand=True, padx=PAD, pady=(PAD, 0))
        rb2 = ttk.Frame(self.book, padding=(0, 6, 0, 0))
        credits = ttk.Frame(rb2)
        credits.pack(anchor="w", pady=(0, 6))
        credit(credits, "LysiX", LLYSIX)
        self.rb2_book = ttk.Notebook(rb2)
        self.rb2_book.pack(fill="both", expand=True)
        self.book.add(rb2, text="  RB2DX Disc Builder  ")
        self.setup_tab = SetupTab(self.rb2_book, self)
        self.modifiers_tab = ModifiersTab(self.rb2_book, self)
        self.songs_tab = SongsTab(self.rb2_book, self)
        self.build_tab = BuildTab(self.rb2_book, self)
        self.results_tab = ResultsTab(self.rb2_book, self)
        self.rb2_book.add(self.setup_tab, text="  Setup  ")
        self.rb2_book.add(self.modifiers_tab, text="  Modifiers  ")
        self.rb2_book.add(self.songs_tab, text="  Songs  ")
        self.rb2_book.add(self.build_tab, text="  Build  ")
        self.rb2_book.add(self.results_tab, text="  Results  ")
        self.amplitude_tab = AmplitudeTab(self.book, self)
        self.book.add(self.amplitude_tab, text="  Amplitude 03  ")
        self.ds_tab = DSTab(self.book, self)
        self.book.add(self.ds_tab, text="  Rock Band 3 DS  ")
        self.rbu_tab = RBUTab(self.book, self)
        self.book.add(self.rbu_tab, text="  Rock Band Unplugged  ")
        self.tools_tab = ToolsTab(self.book, self)
        self.book.add(self.tools_tab, text="  Tools  ")

        self.protocol("WM_DELETE_WINDOW", self.close)
        self.after(120, self._drain)
        self.settings_changed()
        if self.settings.libraries:
            self.songs_tab.scan(False)


    def post(self, kind, payload=None):
        self.events.put((kind, payload))

    def select_tab(self, page):
        page = self.nametowidget(str(page))
        while page.master is not self.book:
            book = page.master
            book.select(page)
            page = book.master
        self.book.select(page)

    def settings_changed(self):
        todo = self.settings.problems()
        pending = tools.missing(self.settings, "rb2")
        if pending:
            todo.insert(0, "Set up these tools on the Tools page: %s"
                        % ", ".join(pending))
        self.status.config(
            text="Ready to build." if not todo
            else "Before building: %s" % todo[0],
            foreground="#2c6e3f" if not todo else "#8a5a00")
        if getattr(self, "songs_tab", None):
            self.songs_tab.update_usage()

    def selection_changed(self, count, fits):
        if not getattr(self, "build_tab", None):
            return
        songs = self.songs_tab.selected_songs()
        self.build_tab.describe(count, fits, planner.disc_bytes(self.settings,
                                                                songs))

    def selection_refresh(self):
        try:
            self.built_state = pipeline.song_state(self.settings,
                                                  self.songs_tab.songs)
        except Exception:
            self.built_state = {}
        self.songs_tab.redraw()


    def _drain(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                self._handle(kind, payload)
        except queue.Empty:
            pass
        self.after(120, self._drain)

    def _handle(self, kind, payload):
        if kind == "call":
            payload()
            return
        tab = self.build_tab
        if kind == "scan_note":
            self.songs_tab.scan_note.config(text=payload)
            return
        if kind == "scan_done":
            self.songs_tab.scanned(*payload)
            return
        if kind == "tool_status":
            self.tools_tab.download_status(payload)
            return
        if kind == "tool_done":
            self.tools_tab.download_finished(payload)
            return
        if kind == "log":
            tab.write(payload)
        elif kind == "stage":
            tab.stage.config(text=payload)
            tab.write("== %s" % payload, "step")
        elif kind == "progress":
            done, total = payload
            tab.bar.config(maximum=total, value=done)
            tab.count.config(text="%d/%d" % (done, total))
        elif kind == "song":
            label, stage, ok, message = payload
            if not ok:
                tab.write("%s: %s - %s" % (label, stage, message), "bad")
            elif message != "already built":
                tab.write("%s: %s %s" % (label, stage, message))
        elif kind == "done":
            tab.write("Finished.", "good")
            tab.finished()
            self.results_tab.show(payload)
            self.select_tab(self.results_tab)
        elif kind == "failed":
            tab.write(payload, "bad")
            tab.finished()
            messagebox.showerror("The build stopped", payload)
        elif kind == "amp_log":
            self.amplitude_tab.write(payload)
        elif kind == "amp_done":
            self.amplitude_tab.write("Finished.", "good")
            self.amplitude_tab.finished(True)
            messagebox.showinfo("Disc written", payload)
        elif kind == "amp_failed":
            self.amplitude_tab.write(payload, "bad")
            self.amplitude_tab.finished(False)
            messagebox.showerror("The build stopped", payload)
        elif kind == "amp_found":
            self.amplitude_tab.show_found(payload)
        elif kind == "amp_auto":
            self.amplitude_tab.show_auto(payload)
        elif kind == "amp_scan_failed":
            self.amplitude_tab.scan_failed(payload)

    def close(self):
        if (self.build_tab.pipeline is not None or self.amplitude_tab.running
                or self.ds_tab.busy or self.rbu_tab.busy):
            if not messagebox.askyesno(
                    "Stop the build?",
                    "A build is running. Close anyway and abandon it?"):
                return
            if self.build_tab.pipeline is not None:
                self.build_tab.pipeline.cancel()
            self.amplitude_tab.cancel.set()
        self.settings.save()
        self.destroy()


def main():
    App().mainloop()
