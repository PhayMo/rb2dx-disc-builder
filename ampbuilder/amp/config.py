import os
import re
import unicodedata

from . import bins, proc

MARKER = r"\[\d+ \d+\]"

TUNNEL_SCALE = 0.6


def _onyx(*args):
    out = proc.run((bins.onyx,) + args, capture_output=True)
    text = (out.stdout or b"").decode("utf-8", "replace")
    err = (out.stderr or b"").decode("utf-8", "replace")
    if not out.returncode:
        return
    dest = args[args.index("--to") + 1] if "--to" in args else ""
    if dest and os.path.isfile(dest) and os.path.getsize(dest) and "Done!" in text:
        return
    raise RuntimeError("onyx %s failed: %s"
                       % (args[0], (err or text).strip()))


def decompile(binary, into):
    _onyx("bin-to-dta", binary, "--to", into, "--bin-sources")
    return into


def compile(text, into):
    _onyx("dta-to-bin", text, "--to", into)
    return into


def span(lines, slot):
    at = [i for i, line in enumerate(lines)
          if re.match(r"^\s+'[A-Z][A-Z0-9_]*'$", line)]
    for n, i in enumerate(at):
        if lines[i].strip() == "'%s'" % slot:
            return i, at[n + 1] if n + 1 < len(at) else len(lines)
    raise KeyError("no song called %s in the config" % slot)


def _one(lines, first, last, key, value):
    want = re.compile(r"^(\s*\(%s '%s')[^)]*\)\s*$" % (MARKER, key))
    for i in range(first, last):
        found = want.match(lines[i])
        if found:
            lines[i] = "%s %s)" % (found.group(1), value)
            return
    raise KeyError("%s has no %s to write to" % (lines[first].strip(), key))


def _rows(lines, first, last, key, rows):
    head = [i for i in range(first, last) if lines[i].strip() == "'%s'" % key]
    if not head:
        raise KeyError("%s has no %s to write to" % (lines[first].strip(), key))
    want = re.compile(r"^(\s*\(%s)[\d\s]*\)\s*$" % MARKER)
    at, written = head[0] + 1, 0
    while at < last and want.match(lines[at]):
        if written >= len(rows):
            raise ValueError("%s wants more rows than the song gives it" % key)
        lines[at] = "%s %s)" % (want.match(lines[at]).group(1),
                                " ".join(str(n) for n in rows[written]))
        at, written = at + 1, written + 1
    if written != len(rows):
        raise ValueError("%s has %d rows and the song gives %d"
                         % (key, written, len(rows)))


def _number(value):
    return "%d" % value if float(value) == int(value) else "%g" % value


def _raw(lines, first, last, key):
    want = re.compile(r"^\s*\(%s '%s'([^)]*)\)\s*$" % (MARKER, key))
    for i in range(first, last):
        found = want.match(lines[i])
        if found:
            return found.group(1).strip()
    return None


def spread_sections(count, song_bars):
    bars = max(int(song_bars), 2)
    step = max(1, (bars - 1) // count)
    return " ".join(str(min(1 + i * step, bars - 1)) for i in range(count))


def fit_sections(sections, song_bars):
    bars = max(int(song_bars), 2)
    last = bars - 1
    placed = []
    for raw in sections:
        n = int(raw)
        if n < 1:
            n = 1
        elif n > last:
            n = last
        if n not in placed:
            placed.append(n)
    if len(placed) < 3:
        for part in spread_sections(3, bars).split():
            n = int(part)
            if n not in placed:
                placed.append(n)
            if len(placed) >= 3:
                break
    placed.sort()
    return placed[:3]


def song_entry(text, slot, source, song_bars, tunnel=None):
    lines = text.split("\n")
    first, last = span(lines, slot)
    _one(lines, first, last, "bpm", _number(source.bpm))
    tunnel = TUNNEL_SCALE if tunnel is None else tunnel
    if tunnel is not None:
        if _raw(lines, first, last, "tunnel_scale") is not None:
            _one(lines, first, last, "tunnel_scale", _number(float(tunnel)))
        else:
            for i in range(first, last):
                found = re.match(r"^(\s*\((%s) )'remix_midi_file'" % MARKER, lines[i])
                if found:
                    lines.insert(i + 1, "%s'tunnel_scale' %s)"
                                 % (found.group(1), _number(float(tunnel))))
                    last += 1
                    break
            else:
                raise KeyError("%s has no remix_midi_file to put tunnel_scale after"
                               % lines[first].strip())
    _one(lines, first, last, "song_bars", song_bars)
    _one(lines, first, last, "remix_song_bars", song_bars)
    remix = _raw(lines, first, last, "remix_section_start_bars")
    if remix:
        _one(lines, first, last, "remix_section_start_bars",
             spread_sections(len(remix.split()), song_bars))
    if len(source.sections) == 3:
        _one(lines, first, last, "section_start_bars",
             " ".join(str(n) for n in fit_sections(source.sections, song_bars)))
    return "\n".join(lines)


def plain(text):
    text = text or ""
    try:
        text = text.encode("latin-1").decode("utf-8")
    except (UnicodeDecodeError, UnicodeEncodeError):
        pass
    folded = unicodedata.normalize("NFKD", text)
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    kept = "".join(ch for ch in folded
                   if 32 <= ord(ch) < 127 and ch not in "\\\"")
    return " ".join(kept.split())


def _string(text, key, value):
    want = re.compile(r"('%s'\s*\n?\s*)(\"|')(.*?)\2" % key, re.S)
    found = want.search(text)
    if not found:
        raise KeyError("no %s in the strings file" % key)
    quote = found.group(2)
    return (text[:found.start()] + found.group(1) + quote
            + value.replace(quote, "") + quote + text[found.end():])


def strings(text, slot, source, genre=None):
    credit = ("Charted by %s." % source.charter) if source.charter else ""
    about = " ".join(part for part in (source.about.strip(), credit) if part)
    title = plain(source.title)
    artist = plain(source.artist)
    writer = plain(source.writer)
    words = {
        "TITLE": title,
        "TITLE_SHORT": title,
        "ARTIST": artist.upper(),
        "ARTIST_SHORT": artist,
        "ARTIST_SHORTEST": artist,
        "BIO": about,
        "LABEL": writer if writer != artist else "",
    }
    if genre:
        words["GENRE"] = genre
    for key, value in words.items():
        try:
            text = _string(text, "%s_%s" % (slot, key), value)
        except KeyError:
            continue
    return text


def splice_song(current, fresh, slot):
    cur, new = current.split("\n"), fresh.split("\n")
    c0, c1 = span(cur, slot)
    n0, n1 = span(new, slot)
    return "\n".join(cur[:c0] + new[n0:n1] + cur[c1:])


def _value(text, key):
    want = re.compile(r"('%s'\s*\n?\s*)(\"|')(.*?)\2" % key, re.S)
    found = want.search(text)
    if not found:
        raise KeyError("no %s in the strings file" % key)
    return found.group(3)


def take_strings(current, fresh, slot):
    keys = re.findall(r"'(%s_[A-Z0-9_]+)'" % slot, fresh)
    for key in dict.fromkeys(keys):
        current = _string(current, key, _value(fresh, key))
    return current


def write(ark, slot, source, song_bars, work, genre=None, log=None,
          retail=None, tunnel=None):
    say = log or (lambda line: None)
    os.makedirs(work, exist_ok=True)
    done = {}
    for name, rewrite, carry in (
            ("freq2_config",
             lambda t: song_entry(t, slot, source, song_bars, tunnel),
             splice_song),
            ("english_songs",
             lambda t: strings(t, slot, source, genre), take_strings)):
        binary = os.path.join(ark, "gen", name + ".txt.bin")
        from_ = os.path.join(retail or ark, "gen", name + ".txt.bin")
        fresh_path = decompile(from_, os.path.join(work, name + ".dta"))
        fresh = rewrite(open(fresh_path, encoding="latin-1").read())
        if (os.path.abspath(from_) != os.path.abspath(binary)
                and os.path.exists(binary)):
            current = decompile(binary, os.path.join(work, name + ".now.dta"))
            fresh = carry(open(current, encoding="latin-1").read(), fresh, slot)
        with open(fresh_path, "w", encoding="latin-1", newline="\n") as fp:
            fp.write(fresh)
        compile(fresh_path, binary)
        done[name] = os.path.getsize(binary)
        say("   %s: %d bytes" % (name + ".txt.bin", done[name]))
    return done


_SONG_GATE = re.compile(
    r"'skill_unlock'\s+[012]\s+'"
    r"|'unlock'\s+3\s+'SPASTIK'"
    r"|'unlock'\s+0\s+'Constructo'")


def _split(text):
    items, i, n = [], 0, len(text)
    while i < n:
        while i < n and text[i] in " \t\r\n":
            i += 1
        if i >= n:
            break
        start = i
        if text[i] == "(":
            depth = 0
            while i < n:
                if text[i] == "(":
                    depth += 1
                elif text[i] == ")":
                    depth -= 1
                    if depth == 0:
                        i += 1
                        break
                i += 1
        elif text[i] == "'":
            i += 1
            while i < n and text[i] != "'":
                i += 1
            i += 1
        elif text[i] == "[":
            while i < n and text[i] != "]":
                i += 1
            i += 1
        else:
            while i < n and text[i] not in " \t\r\n()":
                i += 1
        items.append((start, i, text[start:i]))
    return items


def _find_campaign(text, base=0):
    for start, end, token in _split(text):
        if not token.startswith("("):
            continue
        inner = _split(token[1:-1])
        if any(word == "'campaign'" for _, _, word in inner[:3]):
            return base + start, base + end
        found = _find_campaign(token[1:-1], base + start + 1)
        if found:
            return found
    return None


def _open_node(node):
    inner = _split(node[1:-1])
    marker = inner[0][2]
    cond_start, cond_end = inner[2][0], inner[2][1]
    body = node[1:-1]
    body = body[:cond_start] + "(%s 'always')" % marker + body[cond_end:]
    return "(" + body + ")"


def unlock_songs(text):
    span = _find_campaign(text)
    if not span:
        raise ValueError("the config has no campaign")
    campaign = text[span[0]:span[1]]
    inner = _split(campaign[1:-1])
    name_at = next(i for i, item in enumerate(inner) if item[2] == "'campaign'")
    out, pos, opened = [], 0, 0
    for start, end, token in inner[name_at + 1:]:
        start, end = start + 1, end + 1
        if token.startswith("(") and _SONG_GATE.search(token):
            token = _open_node(token)
            opened += 1
        out.append(campaign[pos:start])
        out.append(token)
        pos = end
    out.append(campaign[pos:])
    if not opened:
        raise ValueError("the campaign has no song gates to open")
    return text[:span[0]] + "".join(out) + text[span[1]:], opened


def write_unlock(ark, work, log=None):
    say = log or (lambda line: None)
    os.makedirs(work, exist_ok=True)
    binary = os.path.join(ark, "gen", "freq2_config.txt.bin")
    path = decompile(binary, os.path.join(work, "freq2_config.unlock.dta"))
    text, opened = unlock_songs(open(path, encoding="latin-1").read())
    with open(path, "w", encoding="latin-1", newline="\n") as fp:
        fp.write(text)
    compile(path, binary)
    say("   every song starts unlocked (%d gates)" % opened)
    return opened
