import json
import os
import queue
import shutil
import threading
import traceback
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from . import package, audio, __version__
from .cli import find_song_folders
from .rom import RB3Rom
from .banner import Banner, add_badge, fit_icon, BADGE_COLORS
from .names import (DEFAULT_LABEL_TITLE, GENRES, ICON_MODES, IMAGE_EXT, KEYS_FROM_LABEL, KEYS_LABELS, TIERS,
                    fmt_len, keys_summary)

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(APP_DIR, 'manager_config.json')
DEFAULT_LIBRARY = os.path.join(APP_DIR, 'library')


try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
    _BaseTk = TkinterDnD.Tk
except Exception:
    TkinterDnD = DND_FILES = None
    _BaseTk = tk.Tk

LOG_PATH = os.path.join(APP_DIR, 'manager.log')


class Manager(_BaseTk):
    def __init__(self):
        super().__init__()
        self.title(f'Rock Band 3 DS - Custom Songs Manager {__version__}')
        self.geometry('1180x760')
        self.minsize(980, 620)
        self.cfg = self._load_cfg()
        self.library_dir = self.cfg.get('library', DEFAULT_LIBRARY)
        os.makedirs(self.library_dir, exist_ok=True)
        self.packages = {}
        self.slots = []
        self.rom_genres = None
        self.busy = False
        self.q = queue.Queue()
        self._build_ui()
        self._setup_drop()
        self.refresh_library()
        if self.cfg.get('base_rom') and os.path.exists(self.cfg['base_rom']):
            self.load_rom_songs()
        else:
            self.log('Select your Rock Band 3 (USA) DS ROM as "Base ROM" to begin.')
        if not audio.ffmpeg_path():
            self.log('WARNING: ffmpeg was not found. Install ffmpeg (or put ffmpeg.exe next to this program) '
                     'to import .ogg/.opus/.mp3 audio. WAV/FLAC/OGG still work through libsndfile.')
        self.after(100, self._poll)

    def _load_cfg(self):
        try:
            with open(CONFIG_PATH, encoding='utf-8') as f:
                return json.load(f)
        except (OSError, ValueError):
            return {'assign': {}, 'extras': [], 'quality': 'original'}

    def save_cfg(self):
        self.cfg['base_rom'] = self.base_var.get()
        self.cfg['out_rom'] = self.out_var.get()
        self.cfg['quality'] = self.quality_var.get()
        if hasattr(self, 'keys_var'):
            self.cfg['keys_mode'] = KEYS_FROM_LABEL.get(self.keys_var.get(), 'auto')
        if hasattr(self, 'title_text'):
            self.cfg['label'] = self.label_settings()
        self.cfg['library'] = self.library_dir
        with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
            json.dump(self.cfg, f, indent=2)

    def _build_ui(self):
        style = ttk.Style(self)
        if 'vista' in style.theme_names():
            style.theme_use('vista')
        style.configure('Treeview', rowheight=22)
        style.configure('Big.TButton', font=('Segoe UI', 11, 'bold'), padding=8)

        topbar = ttk.Frame(self)
        topbar.pack(fill='x', padx=8, pady=(8, 4))
        top = ttk.LabelFrame(topbar, text='ROM')
        top.pack(side='left', fill='both', expand=True)
        self._build_label_panel(topbar)
        self.base_var = tk.StringVar(value=self.cfg.get('base_rom', ''))
        self.out_var = tk.StringVar(value=self.cfg.get('out_rom', ''))
        self.quality_var = tk.StringVar(value=self.cfg.get('quality', 'original'))
        ttk.Label(top, text='Base ROM (clean Rock Band 3 USA):').grid(row=0, column=0, sticky='w', padx=6, pady=3)
        ttk.Entry(top, textvariable=self.base_var).grid(row=0, column=1, sticky='ew', padx=4)
        ttk.Button(top, text='Browse...', command=self.pick_base).grid(row=0, column=2, padx=6)
        ttk.Label(top, text='Output ROM:').grid(row=1, column=0, sticky='w', padx=6, pady=3)
        ttk.Entry(top, textvariable=self.out_var).grid(row=1, column=1, sticky='ew', padx=4)
        ttk.Button(top, text='Browse...', command=self.pick_out).grid(row=1, column=2, padx=6)
        ttk.Label(top, text='Audio quality for new imports:').grid(row=2, column=0, sticky='w', padx=6, pady=3)
        qf = ttk.Frame(top)
        qf.grid(row=2, column=1, sticky='w')
        ttk.Combobox(qf, textvariable=self.quality_var, values=['original', 'high', 'compact'], width=10,
                     state='readonly').pack(side='left')
        ttk.Label(qf, text='  original ~2.6 MB/min, compact ~2 MB/min').pack(side='left')
        ttk.Label(top, text='Keys part for new imports:').grid(row=3, column=0, sticky='w', padx=6, pady=3)
        kf = ttk.Frame(top)
        kf.grid(row=3, column=1, sticky='w')
        self.keys_var = tk.StringVar(value=KEYS_LABELS.get(self.cfg.get('keys_mode', 'auto'), KEYS_LABELS['auto']))
        ttk.Combobox(kf, textvariable=self.keys_var, values=list(KEYS_LABELS.values()), width=24,
                     state='readonly').pack(side='left')
        ttk.Label(kf, text='  (no keys instrument on DS: combined into guitar/bass)').pack(side='left')
        top.columnconfigure(1, weight=1)

        pw = ttk.PanedWindow(self, orient='horizontal')
        pw.pack(fill='both', expand=True, padx=8, pady=4)

        lf = ttk.LabelFrame(pw, text='Custom song library')
        pw.add(lf, weight=1)
        cols = ('title', 'artist', 'len', 'parts', 'keys', 'art')
        self.lib_tree = ttk.Treeview(lf, columns=cols, show='headings', selectmode='extended')
        for c, w, t in zip(cols, (160, 130, 45, 130, 110, 40), ('Title', 'Artist', 'Length', 'Charted parts', 'Keys',
                                                               'Art')):
            self.lib_tree.heading(c, text=t)
            self.lib_tree.column(c, width=w, anchor='w')
        sb = ttk.Scrollbar(lf, orient='vertical', command=self.lib_tree.yview)
        self.lib_tree.configure(yscrollcommand=sb.set)
        self.lib_tree.grid(row=0, column=0, sticky='nsew')
        sb.grid(row=0, column=1, sticky='ns')
        self.lib_tree.bind('<Double-1>', lambda e: self.edit_song())
        bf = ttk.Frame(lf)
        bf.grid(row=1, column=0, columnspan=2, sticky='ew', pady=4)
        ttk.Button(bf, text='Import song folder...', command=self.import_one).pack(side='left', padx=2)
        ttk.Button(bf, text='Import CON files...', command=self.import_cons).pack(side='left', padx=2)
        ttk.Button(bf, text='Import all songs in a folder...', command=self.import_many).pack(side='left', padx=2)
        ttk.Button(bf, text='Edit info...', command=self.edit_song).pack(side='left', padx=2)
        ttk.Button(bf, text='Delete', command=self.delete_song).pack(side='left', padx=2)
        if DND_FILES is not None:
            ttk.Label(lf, text='Tip: drag song folders or CON files onto this window to import them '
                               '(or a .nds to set the base ROM, an image to set the ROM icon). Album art: Edit info.',
                      foreground='#555', wraplength=520).grid(row=2, column=0, columnspan=2, sticky='w', padx=2)
        lf.rowconfigure(0, weight=1)
        lf.columnconfigure(0, weight=1)

        rf = ttk.LabelFrame(pw, text='Game setlist')
        pw.add(rf, weight=1)
        cols = ('n', 'orig', 'custom')
        self.slot_tree = ttk.Treeview(rf, columns=cols, show='headings', selectmode='browse', height=16)
        for c, w, t in zip(cols, (30, 220, 220), ('#', 'Retail song', 'Replaced by')):
            self.slot_tree.heading(c, text=t)
            self.slot_tree.column(c, width=w, anchor='w')
        self.slot_tree.tag_configure('custom', foreground='#0a6b2a')
        sb2 = ttk.Scrollbar(rf, orient='vertical', command=self.slot_tree.yview)
        self.slot_tree.configure(yscrollcommand=sb2.set)
        self.slot_tree.grid(row=0, column=0, sticky='nsew')
        sb2.grid(row=0, column=1, sticky='ns')
        self.slot_tree.bind('<Double-1>', lambda e: self.assign())
        bf2 = ttk.Frame(rf)
        bf2.grid(row=1, column=0, columnspan=2, sticky='ew', pady=4)
        ttk.Button(bf2, text='<< Replace slot with selected custom song', command=self.assign).pack(side='left', padx=2)
        ttk.Button(bf2, text='Restore retail song', command=self.unassign).pack(side='left', padx=2)
        ttk.Button(bf2, text='Auto-fill', command=self.autofill).pack(side='left', padx=2)

        xf = ttk.LabelFrame(rf, text='Extra songs added on top of the 25 (experimental)')
        xf.grid(row=2, column=0, columnspan=2, sticky='nsew', pady=(6, 0))
        self.extra_tree = ttk.Treeview(xf, columns=('song',), show='headings', height=2, selectmode='browse')
        self.extra_tree.heading('song', text='Song')
        self.extra_tree.pack(fill='both', expand=True, side='top')
        bf3 = ttk.Frame(xf)
        bf3.pack(fill='x')
        ttk.Button(bf3, text='Add selected custom song as extra', command=self.add_extra).pack(side='left', padx=2, pady=2)
        ttk.Button(bf3, text='Remove', command=self.remove_extra).pack(side='left', padx=2)
        warn = ttk.Label(xf, text='Extra songs play fine, but the game only has save space for 25 songs: their '
                                  'scores/stars may not be saved correctly. Replacing slots is the safe option.',
                         wraplength=430, foreground='#8a5a00')
        warn.pack(fill='x', padx=4, pady=2)
        warn.bind('<Configure>', lambda e: warn.configure(wraplength=max(200, e.width - 8)))
        rf.rowconfigure(0, weight=1)
        rf.columnconfigure(0, weight=1)

        bot = ttk.Frame(self)
        bot.pack(side='bottom', fill='x', padx=8, pady=(4, 8), before=pw)
        bb = ttk.Frame(bot)
        bb.pack(fill='x')
        self.build_btn = ttk.Button(bb, text='Build ROM', style='Big.TButton', command=self.build)
        self.build_btn.pack(side='left')
        self.prog = ttk.Progressbar(bb, mode='indeterminate', length=200)
        self.prog.pack(side='left', padx=10)
        self.status = ttk.Label(bb, text='')
        self.status.pack(side='left')
        ttk.Button(bb, text='Open library folder', command=lambda: os.startfile(self.library_dir)).pack(side='right')
        self.logbox = tk.Text(bot, height=5, wrap='word', font=('Consolas', 9), state='disabled')
        self.logbox.pack(fill='both', expand=True, pady=(6, 0))

    def _build_label_panel(self, parent):
        lb = self.cfg.get('label', {})
        f = ttk.LabelFrame(parent, text='ROM label (name & icon on your flashcart)')
        f.pack(side='left', fill='y', padx=(8, 0))
        self.label_on = tk.BooleanVar(value=lb.get('enabled', True))
        ttk.Checkbutton(f, text='Change the ROM name and icon', variable=self.label_on,
                        command=self.update_preview).grid(row=0, column=0, columnspan=3, sticky='w', padx=4)
        ttk.Label(f, text='Title\n(3 lines):').grid(row=1, column=0, sticky='nw', padx=4)
        self.title_text = tk.Text(f, width=28, height=3, font=('Segoe UI', 9), wrap='none')
        self.title_text.insert('1.0', lb.get('title', DEFAULT_LABEL_TITLE))
        self.title_text.grid(row=1, column=1, sticky='w', pady=2)
        self.title_text.bind('<KeyRelease>', lambda e: self.update_preview())
        self.icon_mode = tk.StringVar(value=lb.get('icon_mode', ICON_MODES[1]))
        self.badge_var = tk.StringVar(value=lb.get('badge', 'CUSTOM'))
        self.badge_color = tk.StringVar(value=lb.get('badge_color', 'Red'))
        self.icon_path = lb.get('icon_path', '')
        ttk.Label(f, text='Icon:').grid(row=2, column=0, sticky='w', padx=4)
        ttk.Combobox(f, textvariable=self.icon_mode, values=ICON_MODES, state='readonly', width=26).grid(
            row=2, column=1, sticky='w', pady=2)
        bf = ttk.Frame(f)
        bf.grid(row=3, column=1, sticky='w')
        ttk.Label(bf, text='Badge:').pack(side='left')
        ttk.Entry(bf, textvariable=self.badge_var, width=9).pack(side='left', padx=2)
        ttk.Combobox(bf, textvariable=self.badge_color, values=list(BADGE_COLORS), state='readonly',
                     width=7).pack(side='left')
        ttk.Button(f, text='Choose icon image...', command=self.pick_icon).grid(row=4, column=1, sticky='w', pady=2)
        pf = tk.Frame(f, width=100, height=100)
        pf.grid(row=1, column=2, rowspan=4, padx=6, pady=2)
        pf.grid_propagate(False)
        pf.pack_propagate(False)
        self.preview = tk.Label(pf, relief='sunken', background='#d8d8d8')
        self.preview.pack(fill='both', expand=True)
        for v in (self.icon_mode, self.badge_var, self.badge_color):
            v.trace_add('write', lambda *a: self.update_preview())
        self.base_icon = None
        self._preview_img = None
        self.update_preview()

    def label_settings(self):
        return {'enabled': self.label_on.get(), 'title': self.title_text.get('1.0', 'end').strip('\n'),
                'icon_mode': self.icon_mode.get(), 'badge': self.badge_var.get(),
                'badge_color': self.badge_color.get(), 'icon_path': self.icon_path}

    def pick_icon(self):
        p = filedialog.askopenfilename(title='Icon image (shown at 32x32)',
                                       filetypes=[('Images', '*.png *.jpg *.jpeg *.bmp *.gif *.webp'), ('All', '*.*')])
        if p:
            self.icon_path = p
            if 'Custom' not in self.icon_mode.get():
                self.icon_mode.set(ICON_MODES[2])
            self.update_preview()
            self.save_cfg()

    def make_icon(self):
        from PIL import Image
        mode = self.icon_mode.get()
        if 'Custom' in mode:
            if not self.icon_path or not os.path.exists(self.icon_path):
                return None
            img = fit_icon(Image.open(self.icon_path))
        else:
            img = self.base_icon
            if img is None:
                return None
        if 'badge' in mode:
            img = add_badge(img, self.badge_var.get(), BADGE_COLORS.get(self.badge_color.get()))
        return img

    def update_preview(self):
        try:
            from PIL import Image, ImageTk
            img = self.make_icon() if self.label_on.get() else self.base_icon
            if img is None:
                img = self.base_icon
            if img is None:
                self.preview.configure(image='', text='(load ROM)')
                return
            if self.label_on.get() and self.base_banner is not None:
                b = Banner(self.base_banner)
                b.set_icon(img)
                img = b.icon()
            bg = Image.new('RGBA', img.size, (216, 216, 216, 255))
            bg.alpha_composite(img)
            self._preview_img = ImageTk.PhotoImage(bg.resize((96, 96), Image.NEAREST))
            self.preview.configure(image=self._preview_img, text='')
        except Exception as e:
            self.preview.configure(image='', text='preview\nerror')
            self.log(f'Icon preview: {e}')

    base_banner = None

    def _setup_drop(self):
        if DND_FILES is None:
            self.log('(Drag & drop is unavailable: run "pip install tkinterdnd2" to enable it.)')
            return

        def register(w):
            try:
                w.drop_target_register(DND_FILES)
                w.dnd_bind('<<Drop>>', self.on_drop)
            except (tk.TclError, AttributeError):
                pass
            for c in w.winfo_children():
                register(c)
        register(self)

    def on_drop(self, event):
        paths = [os.path.normpath(p) for p in self.tk.splitlist(event.data)]
        roms = [p for p in paths if p.lower().endswith('.nds')]
        images = [p for p in paths if p.lower().endswith(IMAGE_EXT)]
        others = [p for p in paths if p not in roms and p not in images]
        if roms:
            self.base_var.set(roms[0])
            if not self.out_var.get():
                self.out_var.set(os.path.splitext(roms[0])[0] + ' (Custom).nds')
            self.save_cfg()
            self.log(f'Base ROM: {roms[0]}')
            self.load_rom_songs()
            return event.action
        if images and not others:
            self.icon_path = images[0]
            if 'Custom' not in self.icon_mode.get():
                self.icon_mode.set(ICON_MODES[2])
            self.label_on.set(True)
            self.update_preview()
            self.save_cfg()
            self.log(f'ROM icon image: {images[0]}')
            return event.action
        from .conpkg import is_con_file
        todo, skipped = [], []
        for p in others:
            if os.path.isdir(p):
                found = find_song_folders(p)
                (todo.extend(found) if found else skipped.append(p))
            elif is_con_file(p):
                todo.append(p)
            elif p.lower().endswith(('.mid', '.midi', '.chart', '.ini', '.dta')) or \
                    os.path.basename(p).lower() in ('song.ini',):
                folder = os.path.dirname(p)
                if os.path.basename(folder).lower() == 'songs' and p.lower().endswith('.dta'):
                    folder = os.path.dirname(folder)
                todo.append(folder)
            else:
                skipped.append(p)
        todo = list(dict.fromkeys(todo))
        for p in skipped:
            self.log(f'Not a song folder or CON file, skipped: {p}')
        if todo:
            self.log(f'Dropped {len(todo)} song source(s)')
            self._import(todo)
        elif skipped:
            messagebox.showwarning('Nothing to import', 'No song folders (notes.mid / .chart) or Rock Band CON '
                                                        'files were found in what you dropped.')
        return event.action

    def log(self, msg):
        msg = str(msg)
        self.q.put(('log', msg))
        try:
            with open(LOG_PATH, 'a', encoding='utf-8') as f:
                f.write(msg + '\n')
        except OSError:
            pass

    def _poll(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == 'log':
                    self.logbox.configure(state='normal')
                    self.logbox.insert('end', val + '\n')
                    self.logbox.see('end')
                    self.logbox.configure(state='disabled')
                elif kind == 'call':
                    val()
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def run_bg(self, label, fn, done=None):
        if self.busy:
            messagebox.showinfo('Busy', 'Please wait for the current task to finish.')
            return
        self.busy = True
        self.status.configure(text=label)
        self.prog.start(12)
        self.build_btn.state(['disabled'])

        def worker():
            err = None
            try:
                fn()
            except Exception as e:
                err = e
                self.log('ERROR: ' + str(e))
                self.log(traceback.format_exc())

            def finish():
                self.busy = False
                self.prog.stop()
                self.status.configure(text='' if err is None else 'Failed - see log')
                self.build_btn.state(['!disabled'])
                if done:
                    done(err)
            self.q.put(('call', finish))
        threading.Thread(target=worker, daemon=True).start()

    def selected_pkg(self):
        sel = self.lib_tree.selection()
        if not sel:
            messagebox.showinfo('Select a song', 'Select a custom song in the library first.')
            return None
        return self.packages.get(sel[0])

    def refresh_library(self):
        self.packages = {p.song_id: p for p in package.list_library(self.library_dir)}
        self.lib_tree.delete(*self.lib_tree.get_children())
        for sid, p in sorted(self.packages.items(), key=lambda kv: (kv[1].meta['artist'].lower(), kv[1].meta['title'].lower())):
            m = p.meta
            gen = set(m.get('generated_parts') or [])
            parts = ', '.join(k for k in ('drums', 'bass', 'guitar', 'vocals') if k not in gen) or '-'
            self.lib_tree.insert('', 'end', iid=sid, values=(m['title'], m['artist'], fmt_len(m['length_ms']),
                                                             parts, keys_summary(m),
                                                             'yes' if m.get('art_files') else '-'))
        self.cfg['assign'] = {k: v for k, v in self.cfg.get('assign', {}).items() if v in self.packages}
        self.cfg['extras'] = [v for v in self.cfg.get('extras', []) if v in self.packages]
        self.refresh_slots()

    def import_one(self):
        d = filedialog.askdirectory(title='Select a song folder (with notes.mid or notes.chart and audio)')
        if d:
            self._import([d])

    def import_cons(self):
        from .conpkg import is_con_file
        files = filedialog.askopenfilenames(title='Rock Band CON / LIVE files (often have no file extension)',
                                            filetypes=[('All files', '*.*')])
        if not files:
            return
        bad = [f for f in files if not is_con_file(f)]
        if bad:
            messagebox.showwarning('Not a CON', 'These are not CON/LIVE packages and were skipped:\n' +
                                   '\n'.join(os.path.basename(f) for f in bad[:10]))
        files = [f for f in files if f not in bad]
        if files:
            self._import(files)

    def import_many(self):
        d = filedialog.askdirectory(title='Select a folder containing song folders and/or CON files')
        if not d:
            return
        folders = find_song_folders(d)
        if not folders:
            messagebox.showwarning('No songs', 'No song folders (notes.mid / .chart) or CON files were found.')
            return
        if messagebox.askyesno('Import', f'Import {len(folders)} song folder(s)/CON file(s)?'):
            self._import(folders)

    def _import(self, folders):
        q = self.quality_var.get()
        lib = self.library_dir
        keys_mode = KEYS_FROM_LABEL.get(self.keys_var.get(), 'auto')
        self.save_cfg()

        failures = []

        def work():
            ok = 0
            for f in folders:
                try:
                    ok += len(package.import_any(f, lib, q, {'keys_mode': keys_mode}, log=self.log))
                except Exception as e:
                    failures.append(f'{os.path.basename(f)}: {e}')
                    self.log(f'FAILED to import {f}: {e}')
                    self.log(traceback.format_exc())
            self.log(f'Imported {ok} song(s).')

        def done(err):
            self.refresh_library()
            if failures:
                messagebox.showerror('Import problems', f'{len(failures)} import(s) failed:\n\n' +
                                     '\n'.join(failures[:8]) + f'\n\nFull details are in {LOG_PATH}')
        self.run_bg('Importing...', work, done)

    def delete_song(self):
        sel = self.lib_tree.selection()
        if not sel:
            return
        if not messagebox.askyesno('Delete', f'Delete {len(sel)} converted song(s) from the library?\n'
                                             '(Your original song folders are not touched.)'):
            return
        for sid in sel:
            p = self.packages.get(sid)
            if p and os.path.abspath(p.path).startswith(os.path.abspath(self.library_dir)):
                shutil.rmtree(p.path, ignore_errors=True)
        self.refresh_library()
        self.save_cfg()

    def edit_song(self):
        p = self.selected_pkg()
        if not p:
            return
        EditDialog(self, p, self.rom_genres or GENRES, on_save=lambda: (self.refresh_library(), self.save_cfg()))

    def pick_base(self):
        f = filedialog.askopenfilename(title='Rock Band 3 (USA) ROM', filetypes=[('NDS ROM', '*.nds'), ('All', '*.*')])
        if f:
            self.base_var.set(f)
            if not self.out_var.get():
                root, ext = os.path.splitext(f)
                self.out_var.set(root + ' (Custom).nds')
            self.save_cfg()
            self.load_rom_songs()

    def pick_out(self):
        f = filedialog.asksaveasfilename(title='Output ROM', defaultextension='.nds', filetypes=[('NDS ROM', '*.nds')])
        if f:
            self.out_var.set(f)
            self.save_cfg()

    def load_rom_songs(self):
        path = self.base_var.get()
        result = {}

        def work():
            r = RB3Rom(path, log=self.log)
            result['slots'] = [(s.idx, f'{s.artist} - {s.title}') for s in r.songs()]
            result['genres'] = [n for _, _, n in r.genres()]
            result['banner'] = bytes(r.nds.iconBanner)
            self.log(f'ROM OK: {len(result["slots"])} songs.')

        def done(err):
            if err is None:
                self.slots = result['slots']
                self.rom_genres = result['genres']
                self.base_banner = result['banner']
                self.base_icon = Banner(self.base_banner).icon()
                self.update_preview()
                self.cfg['retail'] = self.slots
                self.refresh_slots()
        self.run_bg('Reading ROM...', work, done)

    def refresh_slots(self):
        if not self.slots and self.cfg.get('retail'):
            self.slots = [tuple(x) for x in self.cfg['retail']]
        sel = self.slot_tree.selection()
        self.slot_tree.delete(*self.slot_tree.get_children())
        assign = self.cfg.setdefault('assign', {})
        for n, (idx, name) in enumerate(self.slots, 1):
            sid = assign.get(str(idx))
            p = self.packages.get(sid)
            custom = f'{p.meta["artist"]} - {p.meta["title"]}' if p else ''
            self.slot_tree.insert('', 'end', iid=str(idx), values=(n, name, custom), tags=('custom',) if p else ())
        if sel and self.slot_tree.exists(sel[0]):
            self.slot_tree.selection_set(sel[0])
        self.extra_tree.delete(*self.extra_tree.get_children())
        for sid in self.cfg.setdefault('extras', []):
            p = self.packages.get(sid)
            if p:
                self.extra_tree.insert('', 'end', iid=sid, values=(f'{p.meta["artist"]} - {p.meta["title"]}',))
        used = len([1 for v in assign.values() if v in self.packages])
        self.status.configure(text=f'{used} slot(s) replaced, {len(self.cfg["extras"])} extra song(s)')

    def assign(self):
        p = self.selected_pkg()
        slot = self.slot_tree.selection()
        if not p:
            return
        if not slot:
            messagebox.showinfo('Select a slot', 'Select the retail song to replace in the setlist.')
            return
        self.cfg['assign'][slot[0]] = p.song_id
        self.refresh_slots()
        self.save_cfg()

    def unassign(self):
        slot = self.slot_tree.selection()
        if slot:
            self.cfg['assign'].pop(slot[0], None)
            self.refresh_slots()
            self.save_cfg()

    def autofill(self):
        assigned = set(self.cfg['assign'].values()) | set(self.cfg['extras'])
        free = [str(i) for i, _ in self.slots if str(i) not in self.cfg['assign']]
        todo = [sid for sid in self.lib_tree.get_children() if sid not in assigned]
        for slot, sid in zip(free, todo):
            self.cfg['assign'][slot] = sid
        self.refresh_slots()
        self.save_cfg()

    def add_extra(self):
        p = self.selected_pkg()
        if p and p.song_id not in self.cfg['extras']:
            self.cfg['extras'].append(p.song_id)
            self.refresh_slots()
            self.save_cfg()

    def remove_extra(self):
        sel = self.extra_tree.selection()
        if sel:
            self.cfg['extras'].remove(sel[0])
            self.refresh_slots()
            self.save_cfg()

    def build(self):
        base, out = self.base_var.get(), self.out_var.get()
        if not base or not os.path.exists(base):
            messagebox.showerror('Base ROM', 'Choose your Rock Band 3 (USA) ROM first.')
            return
        if not out:
            messagebox.showerror('Output', 'Choose where to write the new ROM.')
            return
        if os.path.abspath(base) == os.path.abspath(out):
            messagebox.showerror('Output', 'The output ROM must be a different file from the base ROM.')
            return
        self.save_cfg()
        assign = {int(k): self.packages[v] for k, v in self.cfg['assign'].items() if v in self.packages}
        extras = [self.packages[v] for v in self.cfg['extras'] if v in self.packages]
        if not assign and not extras:
            if not messagebox.askyesno('Nothing to do', 'No custom songs are assigned. Build an unmodified copy?'):
                return

        label = self.label_settings()
        icon = self.make_icon() if label['enabled'] else None
        if label['enabled'] and 'Custom' in label['icon_mode'] and icon is None:
            messagebox.showerror('Icon', 'Choose an icon image first (or pick an "Original icon" option).')
            return

        def work():
            r = RB3Rom(base, log=self.log)
            if label['enabled']:
                r.set_label(title=label['title'].strip() or None, icon=icon)
            for slot, p in sorted(assign.items()):
                r.apply_package(slot, p)
            for p in extras:
                r.add_package(p)
            size = r.save(out)
            if size > 512 * 1048576:
                self.log('WARNING: the ROM is larger than 512 MB; most flashcarts/emulators will not load it.')
            elif size > 256 * 1048576:
                self.log('Note: the ROM is larger than 256 MB (works in melonDS/DeSmuME and most flashcarts).')
            self.log('Build finished. Delete or back up your old save if you previously used a different song list.')

        self.run_bg('Building ROM...', work,
                    lambda err: err is None and messagebox.showinfo('Done', f'ROM written to:\n{out}'))


class EditDialog(tk.Toplevel):
    def __init__(self, master, pkg, genres, on_save):
        super().__init__(master)
        self.title('Edit song info')
        self.resizable(False, False)
        self.pkg, self.on_save = pkg, on_save
        m = pkg.meta
        self.vars = {}
        rows = [('Title', 'title', None), ('Artist', 'artist', None), ('Genre', 'genre', genres),
                ('Year', 'year', None)]
        for r, (label, key, choices) in enumerate(rows):
            ttk.Label(self, text=label + ':').grid(row=r, column=0, sticky='w', padx=8, pady=4)
            v = tk.StringVar(value=str(m.get(key, '')))
            self.vars[key] = v
            if choices:
                ttk.Combobox(self, textvariable=v, values=choices, width=38).grid(row=r, column=1, padx=8)
            else:
                ttk.Entry(self, textvariable=v, width=41).grid(row=r, column=1, padx=8)
        r = len(rows)
        ttk.Label(self, text='Difficulty group:').grid(row=r, column=0, sticky='w', padx=8, pady=4)
        self.tier = tk.StringVar(value=TIERS[m['band_tier_override'] + 1] if m.get('band_tier_override') is not None
                                 else 'Auto')
        ttk.Combobox(self, textvariable=self.tier, values=TIERS, state='readonly', width=38).grid(row=r, column=1, padx=8)
        self.keys = tk.StringVar(value=KEYS_LABELS.get(m.get('keys_mode', 'auto'), KEYS_LABELS['auto']))
        if m.get('has_keys'):
            r += 1
            ttk.Label(self, text='Keys part:').grid(row=r, column=0, sticky='w', padx=8, pady=4)
            ttk.Combobox(self, textvariable=self.keys, values=list(KEYS_LABELS.values()), state='readonly',
                         width=38).grid(row=r, column=1, padx=8)
        info = (f"Chart: {m.get('chart_file', '?')}   Expert notes: "
                + ', '.join(f"{k} {m['notes'][k]['expert']}" for k in ('drums', 'bass', 'guitar', 'vocals')))
        if m.get('generated_parts'):
            info += '\nNo chart for: ' + ', '.join(m['generated_parts']) + ' (copied from another part)'
        if m.get('has_keys'):
            info += '\nKeys: ' + keys_summary(m) + '. Changing the keys part re-converts the song from ' \
                                                   'its original folder.'
        ttk.Label(self, text=info, foreground='#555', wraplength=420).grid(row=r + 1, column=0, columnspan=2,
                                                                         padx=8, pady=6, sticky='w')
        af = ttk.LabelFrame(self, text='Album art')
        af.grid(row=0, column=2, rowspan=r + 2, sticky='n', padx=8, pady=4)
        self.cover_choice = None
        self.cover_lbl = ttk.Label(af)
        self.cover_lbl.pack(padx=6, pady=6)
        self.cover_note = ttk.Label(af, foreground='#555', wraplength=150, justify='center')
        self.cover_note.pack(padx=6)
        ttk.Button(af, text='Choose image...', command=self.pick_cover).pack(fill='x', padx=6, pady=(6, 2))
        ttk.Button(af, text='From song', command=lambda: self.set_cover_choice('song')).pack(fill='x', padx=6, pady=2)
        ttk.Button(af, text='Blank', command=lambda: self.set_cover_choice('blank')).pack(fill='x', padx=6, pady=(2, 6))
        self.show_cover(pkg.cover_path(), 'custom image' if m.get('cover_custom') else
                        ('from the song' if m.get('cover') else 'blank (no art found)'))
        if DND_FILES is not None:
            try:
                self.drop_target_register(DND_FILES)
                self.dnd_bind('<<Drop>>', self.on_drop)
            except (tk.TclError, AttributeError):
                pass
        bf = ttk.Frame(self)
        bf.grid(row=r + 2, column=0, columnspan=2, pady=8)
        ttk.Button(bf, text='Save', command=self.save).pack(side='left', padx=4)
        ttk.Button(bf, text='Cancel', command=self.destroy).pack(side='left', padx=4)
        self.transient(master)
        self.grab_set()

    def show_cover(self, path_or_img, note):
        from PIL import Image, ImageTk
        try:
            if path_or_img is None:
                img = Image.new('RGB', (96, 96), (40, 40, 40))
            else:
                from . import art
                src = Image.open(path_or_img) if isinstance(path_or_img, str) else path_or_img
                img = art.preview(art.build_art(src), 'large')
            self._cover_img = ImageTk.PhotoImage(img.resize((144, 144), Image.NEAREST))
            self.cover_lbl.configure(image=self._cover_img)
        except Exception as e:
            messagebox.showerror('Album art', f'Could not read the image:\n{e}', parent=self)
            return False
        self.cover_note.configure(text=note)
        return True

    def pick_cover(self):
        f = filedialog.askopenfilename(parent=self, title='Album art image',
                                       filetypes=[('Images', ' '.join('*' + e for e in IMAGE_EXT)), ('All', '*.*')])
        if f:
            self.set_cover_choice(f)

    def on_drop(self, event):
        paths = [os.path.normpath(p) for p in self.tk.splitlist(event.data)]
        imgs = [p for p in paths if p.lower().endswith(IMAGE_EXT)]
        if imgs:
            self.set_cover_choice(imgs[0])
        return event.action

    def set_cover_choice(self, choice):
        if choice == 'blank':
            self.show_cover(None, 'blank cover')
        elif choice == 'song':
            img = package.source_cover(self.pkg.meta, log=self.master.log)
            if img is None:
                messagebox.showinfo('Album art', 'No album art found in the original song '
                                                 '(album.png / album.jpg, or the CON art).', parent=self)
                return
            self.show_cover(img, 'from the song')
            self._song_cover = img
        elif not self.show_cover(choice, 'custom image: ' + os.path.basename(choice)):
            return
        self.cover_choice = choice

    def save(self):
        m = self.pkg.meta
        if self.cover_choice is not None:
            try:
                if self.cover_choice == 'blank':
                    self.pkg.set_cover(None)
                elif self.cover_choice == 'song':
                    self.pkg.set_cover(self._song_cover, custom=False)
                else:
                    self.pkg.set_cover(self.cover_choice, custom=True)
            except Exception as e:
                messagebox.showerror('Album art', str(e), parent=self)
                return
            m = self.pkg.meta
        for k, v in self.vars.items():
            val = v.get().strip()
            if k == 'year':
                try:
                    val = int(val)
                except ValueError:
                    messagebox.showerror('Year', 'Year must be a number', parent=self)
                    return
            elif not val and k in ('title', 'artist'):
                messagebox.showerror('Missing', f'{k.title()} cannot be empty', parent=self)
                return
            m[k] = val
        t = TIERS.index(self.tier.get())
        if t == 0:
            m.pop('band_tier_override', None)
            if 'band_tier_auto' in m:
                m['band_tier'] = m['band_tier_auto']
        else:
            m.setdefault('band_tier_auto', m.get('band_tier', 2))
            m['band_tier_override'] = t - 1
            m['band_tier'] = t - 1
        self.pkg.save_meta()
        new_keys = KEYS_FROM_LABEL.get(self.keys.get(), 'auto')
        if m.get('has_keys') and new_keys != m.get('keys_mode', 'auto'):
            master, pkg = self.master, self.pkg
            master.run_bg('Re-converting...',
                          lambda: package.reconvert(pkg, master.library_dir, keys_mode=new_keys, log=master.log),
                          lambda err: self.on_save())
        self.on_save()
        self.destroy()


def main():
    app = Manager()
    app.mainloop()


if __name__ == '__main__':
    main()
