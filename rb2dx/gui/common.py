import os
import subprocess
import tkinter as tk
import webbrowser
from tkinter import filedialog, ttk

PAD = 10


def later(widget, fn):
    try:
        widget.after(0, fn)
    except (tk.TclError, RuntimeError):
        pass


def human(n):
    if n >= 1e9:
        return "%.2f GB" % (n / 1e9)
    if n >= 1e6:
        return "%.0f MB" % (n / 1e6)
    return "%.0f KB" % (n / 1e3)


def mmss(seconds):
    return "%d:%02d" % (int(seconds) // 60, int(seconds) % 60)


class ScrollFrame(ttk.Frame):

    def __init__(self, parent, **kw):
        super().__init__(parent, **kw)
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.bar = ttk.Scrollbar(self, orient="vertical",
                                 command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.bar.set)

        self.body = ttk.Frame(self.canvas)
        self._window = self.canvas.create_window(0, 0, anchor="nw",
                                                 window=self.body)
        self.body.bind("<Configure>", self._contents_changed)
        self.canvas.bind("<Configure>", self._widen)
        for widget in (self.canvas, self.body):
            widget.bind("<MouseWheel>", self._wheel)

    def _contents_changed(self, _=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        needed = self.body.winfo_reqheight() > self.canvas.winfo_height()
        if needed:
            self.bar.grid(row=0, column=1, sticky="ns")
        else:
            self.bar.grid_remove()

    def _widen(self, event):
        self.canvas.itemconfigure(self._window, width=event.width)
        self._contents_changed()

    def _wheel(self, event):
        if self.body.winfo_reqheight() > self.canvas.winfo_height():
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")


class Section(ttk.LabelFrame):

    def __init__(self, parent, title, **kw):
        super().__init__(parent, text=" %s " % title, padding=PAD, **kw)
        self.columnconfigure(1, weight=1)
        self._row = 0
        self._hints = []
        self.bind("<Configure>", self._wrap_hints)

    def add_row(self, label, widget, extra=None, hint=None):
        ttk.Label(self, text=label).grid(row=self._row, column=0, sticky="w",
                                         padx=(0, PAD), pady=3)
        widget.grid(row=self._row, column=1, sticky="ew", pady=3)
        if extra is not None:
            extra.grid(row=self._row, column=2, sticky="w", padx=(6, 0), pady=3)
        self._row += 1
        if hint:
            note = ttk.Label(self, text=hint, foreground="#666", justify="left")
            note.grid(row=self._row, column=1, columnspan=2, sticky="w",
                      pady=(0, 4))
            self._hints.append(note)
            self._row += 1
        return widget

    def _wrap_hints(self, event):
        first = self.grid_bbox(column=0, row=0)
        indent = (first[2] + PAD) if first else 0
        room = max(event.width - indent - 3 * PAD, 200)
        for note in self._hints:
            if int(note.cget("wraplength") or 0) != room:
                note.configure(wraplength=room)


class PathRow:

    def __init__(self, section, label, kind="dir", hint=None,
                 on_change=None, filetypes=None, others=(), extension=".iso"):
        self.var = tk.StringVar()
        self.kind = kind
        self.extension = extension
        self.filetypes = filetypes or [("Disc image", "*.iso"),
                                       ("All files", "*.*")]
        self.on_change = on_change
        frame = ttk.Frame(section)
        frame.columnconfigure(0, weight=1)
        self.entry = ttk.Entry(frame, textvariable=self.var)
        self.entry.grid(row=0, column=0, sticky="ew")
        self.button = ttk.Button(frame, text="Browse...", width=10,
                                 command=self.browse)
        self.button.grid(row=0, column=1, padx=(6, 0))
        self.others = []
        for at, (text, what) in enumerate(others):
            button = ttk.Button(frame, text=text, width=max(10, len(text) + 2),
                                command=lambda value=what: self.set(
                                    value() if callable(value) else value))
            button.grid(row=0, column=2 + at, padx=(6, 0))
            self.others.append(button)
        section.add_row(label, frame, hint=hint)
        self.var.trace_add("write", lambda *_: self.on_change and self.on_change())

    def enable(self, on):
        for widget in [self.entry, self.button] + self.others:
            widget.state(["!disabled"] if on else ["disabled"])

    def browse(self):
        current = self.var.get()
        start = current if os.path.isdir(current) else os.path.dirname(current)
        if self.kind == "dir":
            picked = filedialog.askdirectory(initialdir=start or None,
                                             mustexist=False)
        elif self.kind == "open":
            picked = filedialog.askopenfilename(initialdir=start or None,
                                                filetypes=self.filetypes)
        else:
            picked = filedialog.asksaveasfilename(
                initialdir=start or None, defaultextension=self.extension,
                initialfile=os.path.basename(current) or "custom" + self.extension,
                filetypes=self.filetypes)
        if picked:
            self.var.set(os.path.normpath(picked))

    def get(self):
        return self.var.get().strip()

    def set(self, value):
        self.var.set(value or "")


def credit(parent, name, url):
    ttk.Label(parent, text=name + ":").pack(side="left")
    link = tk.Label(parent, text=url, fg="#1a5fb4", cursor="hand2",
                    font=("TkDefaultFont", 9, "underline"))
    link.pack(side="left", padx=(4, 12))
    link.bind("<Button-1>", lambda e: webbrowser.open(url))


def reveal(path):
    if not path:
        return
    if os.path.isfile(path):
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    elif os.path.isdir(path):
        subprocess.Popen(["explorer", os.path.normpath(path)])


class UsageBar(tk.Canvas):

    BASE = "#7c8ea0"
    SONGS = "#3f8f4f"
    OVER = "#b03a3a"
    EMPTY = "#e4e6e9"

    def __init__(self, parent, height=26, **kw):
        super().__init__(parent, height=height, highlightthickness=0,
                         background=self.EMPTY, **kw)
        self.base = 0
        self.songs = 0
        self.limit = 1
        self.bind("<Configure>", lambda e: self._draw())

    def show(self, base, songs, limit):
        self.base, self.songs, self.limit = base, songs, max(limit, 1)
        self._draw()

    def _draw(self):
        self.delete("all")
        width = self.winfo_width()
        height = self.winfo_height()
        if width <= 1:
            return
        scale = width / float(max(self.limit, self.base + self.songs))
        base_w = self.base * scale
        song_w = self.songs * scale
        over = self.base + self.songs > self.limit
        self.create_rectangle(0, 0, base_w, height, fill=self.BASE, width=0)
        self.create_rectangle(base_w, 0, base_w + song_w, height,
                              fill=self.OVER if over else self.SONGS, width=0)
        limit_x = self.limit * scale
        if limit_x < width - 1:
            self.create_line(limit_x, 0, limit_x, height, fill="#333", width=2)
        self.create_text(8, height / 2, anchor="w", fill="white" if base_w > 90
                         else "#333", text="base game %s" % human(self.base))
        self.create_text(width - 8, height / 2, anchor="e", fill="#333",
                         text="%s of %s" % (human(self.base + self.songs),
                                            human(self.limit)))
