import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .. import tools
from .common import PAD, credit


class ToolsTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=PAD)
        self.app = app
        self.dialog = None
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        ttk.Label(self, foreground="#444", justify="left", wraplength=900,
                  text="Shared by every game. Download what's missing or point "
                       "to your own copy with Locate.").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        cols = ("state", "games", "path")
        self.tree = ttk.Treeview(self, columns=cols, show="tree headings",
                                 selectmode="browse")
        self.tree.heading("#0", text="Tool")
        for col, text, width, stretch in (
                ("state", "Status", 110, False), ("games", "Used by", 200, False),
                ("path", "Location", 500, True)):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width, stretch=stretch)
        self.tree.column("#0", width=100, stretch=False)
        self.tree.grid(row=1, column=0, sticky="nsew")
        bar = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        bar.grid(row=1, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.tag_configure("bad", foreground="#b03a3a")

        buttons = ttk.Frame(self)
        buttons.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(PAD, 0))
        self.download_btn = ttk.Button(buttons, text="Download what's missing",
                                       command=self.download)
        self.download_btn.pack(side="left")
        ttk.Button(buttons, text="Locate the selected tool...",
                   command=self.locate).pack(side="left", padx=6)
        self.packages_btn = ttk.Button(
            buttons, text="Install the Python packages",
            command=self.install_packages)
        self.packages_btn.pack(side="left", padx=6)
        self.tool_note = ttk.Label(self, text="", foreground="#666",
                                   justify="left", wraplength=900)
        self.tool_note.grid(row=3, column=0, columnspan=2, sticky="w",
                            pady=(6, 0))
        ttk.Label(self, foreground="#8a5a00", justify="left", wraplength=900,
                  text="at3tool and ps2str are from Sony's dev kits, so you have "
                       "to find them yourself and use Locate.").grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(6, 0))
        links = ttk.Frame(self)
        links.grid(row=5, column=0, columnspan=2, sticky="w", pady=(6, 0))
        credit(links, "Making ATRAC3 files with at3tool",
               "https://www.pspunk.com/psp-atrac3/")
        links2 = ttk.Frame(self)
        links2.grid(row=6, column=0, columnspan=2, sticky="w", pady=(2, 0))
        credit(links2, "Installing custom songs for Rock Band 2 Deluxe (video)",
               "https://www.youtube.com/watch?v=kfXz4LOBucg")

        self.refresh(adopt=True)


    def refresh(self, adopt=False):
        settings = self.app.settings
        rows = tools.check_all(settings)
        missing = [t.key for t, _, ok, _ in rows if not ok]
        if adopt and missing:
            found = tools.find_local(settings, missing)
            if found:
                settings.tools.update(found)
                settings.save()
                rows = tools.check_all(settings)
                missing = [t.key for t, _, ok, _ in rows if not ok]

        chosen = self.tree.focus()
        self.tree.delete(*self.tree.get_children())
        for tool, path, ok, detail in rows:
            name = "mid2rbu.py" if tool.key == "mid2rbu" else tool.key
            self.tree.insert("", "end", iid=tool.key, text=name, values=(
                detail, tools.used_by(tool),
                path or tool.source), tags=() if ok else ("bad",))
        self.tree.insert("", "end", iid="packages", text="packages", values=(
            "checking...", tools.GAME_NAMES["rbu"],
            "pip, into the Python above"))
        if chosen and self.tree.exists(chosen):
            self.tree.focus(chosen)
            self.tree.selection_set(chosen)

        downloadable = [k for k in missing if tools.BY_KEY[k].downloadable]
        self.download_btn.state(["!disabled"] if downloadable else ["disabled"])
        manual = [k for k in missing if not tools.BY_KEY[k].downloadable]
        self.tool_note.config(
            text="" if not manual else
            "%s must be supplied by hand - select it and choose Locate."
            % ", ".join(manual))
        self.check_packages()
        self.app.settings_changed()

    def check_packages(self):
        python = self.app.settings.tools.get("python", "")
        self.packages_btn.state(["disabled"])

        def work():
            ok, detail = tools.packages_state(python)
            self.app.post("call", lambda: self._show_packages(ok, detail))

        threading.Thread(target=work, daemon=True).start()

    def _show_packages(self, ok, detail):
        if not self.tree.exists("packages"):
            return
        self.tree.set("packages", "state", detail)
        self.tree.item("packages", tags=() if ok else ("bad",))
        python_ok = tools.validate(tools.BY_KEY["python"],
                                   self.app.settings.tools.get("python", ""))[0]
        self.packages_btn.state(["!disabled"] if python_ok and not ok
                                else ["disabled"])

    def locate(self):
        key = self.tree.focus()
        if not key or key not in tools.BY_KEY:
            messagebox.showinfo("Locate a tool",
                                "Select a tool in the list first.")
            return
        tool = tools.BY_KEY[key]
        picked = filedialog.askopenfilename(
            title="Find %s" % tool.exe,
            filetypes=[(tool.exe, tool.exe), ("All files", "*.*")])
        if not picked:
            return
        ok, why = tools.validate(tool, picked)
        if not ok:
            messagebox.showerror("That does not look right",
                                 "%s: %s" % (os.path.basename(picked), why))
            return
        self.app.settings.tools[key] = os.path.normpath(picked)
        self.app.settings.save()
        self.refresh()


    def _busy(self, title):
        self.download_btn.state(["disabled"])
        self.packages_btn.state(["disabled"])
        self.dialog = tk.Toplevel(self)
        self.dialog.title(title)
        self.dialog.transient(self.winfo_toplevel())
        self.dialog.resizable(False, False)
        self.dialog_label = ttk.Label(self.dialog, text="Starting...", width=52)
        self.dialog_label.pack(padx=PAD, pady=(PAD, 4), anchor="w")
        bar = ttk.Progressbar(self.dialog, length=380, mode="indeterminate")
        bar.pack(padx=PAD, pady=(0, PAD))
        bar.start(20)

    def download(self):
        self.refresh(adopt=True)
        keys = [k for k in tools.missing(self.app.settings)
                if tools.BY_KEY[k].downloadable]
        if not keys:
            return
        self._busy("Downloading tools")
        post = self.app.post

        def work():
            try:
                tools.install(
                    keys, self.app.settings,
                    progress=lambda done, total: post(
                        "tool_status", "Downloading... %s" % _size(done, total)),
                    status=lambda text: post("tool_status", text))
                post("tool_done", None)
            except Exception as exc:
                post("tool_done", str(exc))

        threading.Thread(target=work, daemon=True).start()

    def install_packages(self):
        self._busy("Installing Python packages")
        self.dialog_label.config(text="pip install %s ..." % " ".join(tools.PACKAGES))
        post = self.app.post

        def work():
            try:
                tools.install_packages(self.app.settings)
                post("tool_done", None)
            except Exception as exc:
                post("tool_done", str(exc))

        threading.Thread(target=work, daemon=True).start()

    def download_status(self, text):
        if self.dialog is not None:
            self.dialog_label.config(text=text)

    def download_finished(self, error):
        if self.dialog is not None:
            self.dialog.destroy()
            self.dialog = None
        self.refresh()
        if error:
            messagebox.showerror("Could not set up everything",
                                 "%s\n\nYou can still fetch it yourself and "
                                 "point at it with Locate." % error)


def _size(done, total):
    if total:
        return "%.0f%% of %.0f MB" % (100.0 * done / total, total / 1e6)
    return "%.0f MB so far" % (done / 1e6)
