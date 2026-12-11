import argparse
import os
import sys

from . import package
from .banner import BADGE_COLORS
from .chartconv import KEYS_MODES
from .rom import RB3Rom

DEFAULT_LIBRARY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'library')


SKIP_EXT = ('.ogg', '.opus', '.mp3', '.wav', '.flac', '.mid', '.midi', '.chart', '.ini', '.png', '.jpg',
            '.jpeg', '.txt', '.json', '.dta', '.mogg', '.adx', '.xbd', '.nds', '.zip', '.7z', '.rar', '.exe', '.dll')


def find_song_folders(path):
    from .conpkg import is_con_file, is_extracted_con
    from .unplugged import kind as unplugged_kind
    if os.path.isfile(path):
        return [path] if is_con_file(path) else []
    out = []
    for root, dirs, files in os.walk(path):
        if is_extracted_con(root) or unplugged_kind(root):
            out.append(root)
            dirs[:] = []
            continue
        low = [f.lower() for f in files]
        if any(f.endswith(('.mid', '.midi', '.chart')) for f in low):
            out.append(root)
        for f in files:
            if not f.lower().endswith(SKIP_EXT) and is_con_file(os.path.join(root, f)):
                out.append(os.path.join(root, f))
    return sorted(out)


def main(argv=None):
    ap = argparse.ArgumentParser(prog='rb3ds', description='Rock Band 3 (DS) custom song tool')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('list', help='list the songs in a ROM')
    p.add_argument('rom')
    p = sub.add_parser('import', help='convert song folders / Rock Band CON files into the library')
    p.add_argument('folders', nargs='+')
    p.add_argument('--library', default=DEFAULT_LIBRARY)
    p.add_argument('--quality', default='original', choices=['original', 'high', 'compact'])
    p.add_argument('--keys', default='auto', choices=list(KEYS_MODES),
                   help='how a keys chart is used (default: merged into the guitar track)')
    p = sub.add_parser('library', help='list converted songs')
    p.add_argument('--library', default=DEFAULT_LIBRARY)
    p = sub.add_parser('build', help='write a new ROM with custom songs')
    p.add_argument('rom')
    p.add_argument('out')
    p.add_argument('--replace', action='append', default=[], metavar='SLOT=SONG_ID')
    p.add_argument('--add', action='append', default=[], metavar='SONG_ID')
    p.add_argument('--library', default=DEFAULT_LIBRARY)
    p.add_argument('--title', help='ROM title shown by flashcart menus; use \\n between the (up to 3) lines')
    p.add_argument('--icon', help='image file for the 32x32 ROM icon')
    p.add_argument('--badge', help='short text ribbon drawn on the icon, e.g. CUSTOM or V2')
    p.add_argument('--badge-color', default='Red', choices=list(BADGE_COLORS))
    a = ap.parse_args(argv)

    if a.cmd == 'list':
        r = RB3Rom(a.rom)
        for s in r.songs():
            print(f'{s.idx:3d}  {s.artist} - {s.title}   [{s.genre}, {s.decade}]')
    elif a.cmd == 'import':
        os.makedirs(a.library, exist_ok=True)
        folders = []
        for f in a.folders:
            folders += find_song_folders(f) or [f]
        for f in folders:
            try:
                for pkg in package.import_any(f, a.library, a.quality, {'keys_mode': a.keys}):
                    print('  ->', pkg.song_id)
            except Exception as e:
                print(f'  FAILED: {e}')
    elif a.cmd == 'library':
        for pkg in package.list_library(a.library):
            m = pkg.meta
            print(f'{pkg.song_id:40s} {m["artist"]} - {m["title"]}  ({m["length_ms"] // 60000}:{m["length_ms"] // 1000 % 60:02d})')
    elif a.cmd == 'build':
        lib = {p.song_id: p for p in package.list_library(a.library)}
        r = RB3Rom(a.rom)
        if a.title or a.icon or a.badge:
            r.set_label(title=a.title.replace('\\n', '\n') if a.title else None, icon=a.icon,
                        badge=a.badge, badge_color=a.badge_color)
        for spec in a.replace:
            slot, sid = spec.split('=', 1)
            r.apply_package(int(slot), lib[sid])
        for sid in a.add:
            r.add_package(lib[sid])
        r.save(a.out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
