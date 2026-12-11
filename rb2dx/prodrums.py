import hashlib
import math
import os
import re
import shutil
import struct

from . import milo, mips, proc
from .errors import BuildError

SCENES = ("track/gen/trackpanel.milo_ps2", "track/gen/trackpanel_hth.milo_ps2")
PANEL = "ui/gen/track_panel.dtb"
TABLE = "config/gen/track_graphics.dtb"

LANES = ("yellow", "blue", "green")
LEFTY_GEMS = {"yellow": "blue", "blue": "yellow", "green": "red"}
COLOURS = ("yellow", "blue", "green", "red")
PAD = "prism_gem_drum_%s.mesh"
GLOW = "prism_glow_drum_%s.mesh"
CYMBAL = "cymbal_gem_%s.mesh"
WIDGET = "cymbal_gem_%s.wid"
STYLE = "prism_gem_drum_style.mesh"
STYLE_GLOW = "prism_glow_drum_style.mesh"
STYLE_CYMBAL = "cymbal_gem_style.mesh"
STYLE_WIDGET = "cymbal_gem_style.wid"

SHAPE = {"across": 2.50, "along": 2.50, "thick": 0.13, "bell": 0.54,
         "tilt": 0.0, "sits": 0.32, "points": 12, "border": 0.13}

def _rings(shape):
    thick, bell = shape["thick"], shape["bell"]
    body, edge = thick + bell * 0.22, thick * 0.45
    starts = 1.0 - shape["border"]
    seam = body + (edge - body) * (starts - 0.36) / (1.00 - 0.36)
    return ((0.15, thick + bell, "glow middle"),
            (0.36, body, "glow middle"),
            (starts, seam, "glow rim"),
            (starts, seam, "white rim"),
            (1.00, edge, "white rim"))


SHAPES = {}

BATCH = 14


def _batched(strip):
    if len(strip) <= BATCH:
        return [strip]
    runs, at = [], 0
    while at < len(strip) - 2:
        runs.append(strip[at:at + BATCH])
        at += BATCH - 2
    return runs

WHITE = bytes.fromhex("0000803f") * 4
STRIDE = 72
POSITION = 24
SHEET = 40

HOOK = "{$this set_track_out})"
LANE_SCRIPT = """
    {unless
     {exists %(widget)s}
     {do
      ($wid
       {new TrackWidget %(widget)s})
      {$wid copy %(from)s 0}
      {drum_gems.grp add_object $wid}
      {while
       {$wid size (meshes)}
       {$wid remove (meshes 0)}}
      {$wid insert (meshes 0) {object %(mesh)s}}
      {$wid set max_meshes 1}}}"""
SCRIPT = """
  {$this
   iterate
   TrackDir
   $dir
   {with
    $dir
    {if
     {exists %(mesh)s}%(lanes)s
     {$dir sync_objects}}}}"""

RIGHTY = ("#define DRUM_SET", "#define DRUM_LEFTY")
LEFTY = ("#define DRUM_LEFTY", "(use_char_tex TRUE)")


def _gems():
    return ([(PAD % colour, GLOW % colour, CYMBAL % colour, colour) for colour in COLOURS]
            + [(STYLE, STYLE_GLOW, STYLE_CYMBAL, "style")])


def _widgets():
    return ([(WIDGET % colour, "drum_%s.wid" % colour, CYMBAL % colour)
             for colour in COLOURS]
            + [(STYLE_WIDGET, "drum_star.wid", STYLE_CYMBAL)])


def _say(log, text):
    if log:
        log(text)


def _vertices(body):
    at = body.find(WHITE)
    while at >= 0:
        start = at - POSITION
        if start >= 4:
            count, = struct.unpack_from("<I", body, start - 4)
            if (1 <= count <= 4096 and start + count * STRIDE + 4 <= len(body)
                    and all(body[start + i * STRIDE + POSITION:
                                 start + i * STRIDE + POSITION + len(WHITE)] == WHITE
                            for i in range(count))):
                return [start + i * STRIDE for i in range(count)]
        at = body.find(WHITE, at + 1)
    raise BuildError("A drum gem is not laid out the way this expects, so the cymbals "
                     "cannot be made. Is that folder a Deluxe PS2 release?")


def _read(body):
    return [(struct.unpack_from("<3f", body, at),
             struct.unpack_from("<3f", body, at + 12),
             body[at + SHEET:at + STRIDE]) for at in _vertices(body)]


def _unit(vector):
    x, y, z = vector
    long = (x * x + y * y + z * z) ** 0.5 or 1.0
    return x / long, y / long, z / long


def _about(points):
    mid = tuple((min(p[i] for p in points) + max(p[i] for p in points)) / 2
                for i in range(3))
    far = max(sum((p[i] - mid[i]) ** 2 for i in range(3)) ** 0.5 for p in points)
    return mid, far


CORE, SHOULDER = 0.48, 0.44


def _lit(pad, glow, along):
    ups = [struct.unpack_from("<2f", tail, 0) for _pos, _normal, tail in glow]
    us, vs = [u for u, _v in ups], [v for _u, v in ups]
    tail = max(pad, key=lambda v: v[0][2])[2]
    return struct.pack("<2f", (min(us) + max(us)) / 2,
                       min(vs) + (max(vs) - min(vs)) * along) + tail[8:]


def _anchors(pad, glow, white):
    tall = max(v[0][2] for v in pad) / 2
    middle = [v for v in pad if abs(v[0][0]) < 0.1] or pad
    return {"glow middle": _lit(pad, glow, CORE),
            "glow rim": _lit(pad, glow, SHOULDER),
            "white rim": _lit(pad, white, CORE),
            "top middle": max(middle, key=lambda v: v[0][2])[2],
            "bottom middle": min(middle, key=lambda v: v[0][2])[2],
            "top outer": max((v for v in pad if v[0][2] > tall),
                             key=lambda v: abs(v[0][0]))[2],
            "bottom outer": max((v for v in pad if v[0][2] <= tall),
                                key=lambda v: abs(v[0][0]))[2]}


def _round(shape):
    across, along = shape["across"], shape["along"]
    points = shape["points"]
    rings = _rings(shape)
    slopes = []
    for at, ring in enumerate(rings):
        inner, outer = rings[max(0, at - 1)], rings[min(len(rings) - 1, at + 1)]
        run = (outer[0] - inner[0]) * (across + along) / 2
        slopes.append((outer[1] - inner[1]) / run if run else 0.0)

    verts = []
    for at, (out, high, role) in enumerate(rings):
        for turn in range(points):
            angle = 2 * math.pi * turn / points
            cx, cy = math.cos(angle), math.sin(angle)
            radial = _unit((cx / across, cy / along, 0.0))
            normal = _unit((-slopes[at] * radial[0], -slopes[at] * radial[1], 1.0))
            verts.append(((across * out * cx, along * out * cy, high), normal, role))

    top = list(range(points))
    strips = _batched([top[0]] + [top[(1 + step // 2) if step % 2 == 0 else -(1 + step // 2)]
                                  for step in range(points - 1)])
    for at in range(len(rings) - 1):
        if rings[at][:2] == rings[at + 1][:2]:
            continue
        above, below = at * points, (at + 1) * points
        strip = []
        for turn in range(points + 1):
            strip += [above + turn % points, below + turn % points]
        strips += _batched(strip)
    return verts, strips


def _triangles(strips):
    faces = []
    for strip in strips:
        for at in range(len(strip) - 2):
            one, two, three = strip[at:at + 3]
            if len({one, two, three}) == 3:
                faces.append((one, two, three) if at % 2 == 0 else (two, one, three))
    return faces


def _facing(verts, faces):
    for one, two, three in faces:
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = (verts[i][0] for i in (one, two, three))
        edge = ((by - ay) * (cz - az) - (bz - az) * (cy - ay),
                (bz - az) * (cx - ax) - (bx - ax) * (cz - az),
                (bx - ax) * (cy - ay) - (by - ay) * (cx - ax))
        said = [sum(verts[i][1][axis] for i in (one, two, three)) / 3 for axis in range(3)]
        if sum(edge[axis] * said[axis] for axis in range(3)) <= 0:
            return False
    return True


def _place(verts, shape):
    lean = math.radians(shape["tilt"])
    fall, rise = math.cos(lean), math.sin(lean)
    up = shape["sits"] - min(y * rise + z * fall
                             for (_x, y, z), _n, _r in _round(shape)[0])
    return [((x, y * fall - z * rise, y * rise + z * fall + up),
             (nx, ny * fall - nz * rise, ny * rise + nz * fall), role)
            for (x, y, z), (nx, ny, nz), role in verts]


def _geometry(verts, strips):
    faces = _triangles(strips)
    indices = [at for strip in strips for at in strip]
    out = bytearray(struct.pack("<I", len(verts)))
    for pos, normal, sheet in verts:
        out += struct.pack("<3f", *pos) + struct.pack("<3f", *normal) + WHITE + sheet
    out += struct.pack("<I", len(faces))
    for face in faces:
        out += struct.pack("<3H", *face)
    out += struct.pack("<2I", 1, len(faces)) + b"\x00"
    out += struct.pack("<2I", len(strips), len(indices))
    ends = 0
    for strip in strips:
        ends += len(strip)
        out += struct.pack("<I", ends)
    for at in indices:
        out += struct.pack("<H", at)
    return bytes(out)


def _sphere(head, was):
    tag = struct.pack("<I", len(was)) + was.encode("latin-1")
    owner = head.find(tag)
    for length in range(1, 65):
        start = owner - 4 - length
        if start < 20:
            continue
        size, = struct.unpack_from("<I", head, start)
        if size == length and all(32 <= c < 127 for c in head[start + 4:start + 4 + length]):
            return start - 20
    raise BuildError("Nothing in %s names the material it is drawn with, so where it says "
                     "what it is culled against cannot be found." % was)


def _head(body, was, name, points):
    tag = struct.pack("<I", len(was)) + was.encode("latin-1")
    if body.count(tag) != 1:
        raise BuildError("%s does not name itself once, so the cymbal built on it would "
                         "draw the shape it was built on." % was)
    head = bytearray(body[:_vertices(body)[0] - 4].replace(
        tag, struct.pack("<I", len(name)) + name.encode("latin-1")))

    at = _sphere(head, name)
    was_mid, was_far = _about([pos for pos, _n, _s in _read(body)])
    said = struct.unpack_from("<4f", head, at)
    if (any(abs(said[i] - was_mid[i]) > 0.05 for i in range(3))
            or abs(said[3] - was_far) > 0.1):
        raise BuildError("%s does not say what it is culled against where this expects, so "
                         "a cymbal built on it could be culled as the wrong size." % was)
    mid, far = _about([pos for pos, _n, _r in points])
    struct.pack_into("<4f", head, at, mid[0], mid[1], mid[2], far)
    return bytes(head)


def _cymbal(body, glow, white, was, name, shape=SHAPE):
    verts, strips = _round(shape)
    verts = _place(verts, shape)
    if not _facing(verts, _triangles(strips)):
        raise BuildError("A cymbal came out with its strips the wrong way about, which would "
                         "leave holes in it or nothing at all where it should be.")
    sheet = _anchors(_read(body), _read(glow), _read(white))
    return (_head(body, was, name, verts)
            + _geometry([(pos, normal, sheet[role]) for pos, normal, role in verts], strips))


def _scene(settings, rel, log=None):
    live = os.path.join(settings.ark_build, *rel.split("/"))
    if not os.path.exists(live):
        raise BuildError("%s is not in the unpacked game, so the cymbals cannot be drawn. "
                         "Is that folder a Deluxe PS2 release?" % rel)
    raw, splits = milo.inflate(live)
    before = milo.dirs(raw, "TrackDir")
    drums = [track for track in before if track.holds(PAD % LANES[0])]
    if not drums:
        raise BuildError("No drum track in %s holds %s, so there is nothing to make a "
                         "cymbal out of." % (rel, PAD % LANES[0]))

    wanted = []
    pokes, splices = [], []
    for track in drums:
        for was, glow, name, shape in _gems():
            for held in (was, glow, STYLE_GLOW):
                if not track.holds(held):
                    raise BuildError("A drum track in %s does not hold %s, so there is nothing "
                                     "to make a cymbal out of." % (rel, held))
            if track.holds(name):
                raise BuildError("A drum track in %s already holds %s." % (rel, name))
            body = _cymbal(track.body(was), track.body(glow), track.body(STYLE_GLOW),
                           was, name, SHAPES.get(shape, SHAPE))
            track.insert(was, "Mesh", name, body)
            wanted.append((before.index(track), name, body))
        mine, theirs = track.changes()
        pokes += mine
        splices += theirs

    work = settings.work_dir("prodrums")
    made = os.path.join(work, os.path.basename(rel))
    with open(made, "wb") as fp:
        fp.write(milo.repack(raw, splits, pokes, splices))

    over, _splits = milo.inflate(made)
    after = milo.dirs(over, "TrackDir")
    if len(after) != len(before):
        raise BuildError("%s reads back with %d tracks in it rather than %d, so it is not "
                         "safe to put on a disc." % (rel, len(after), len(before)))
    for which, name, body in wanted:
        track = after[which]
        if not track.holds(name) or track.body(name) != body:
            raise BuildError("%s does not read back out of %s, so it is not safe to put "
                             "on a disc." % (name, rel))
    for was, now in zip(before, after):
        for name, (start, end) in was.bodies.items():
            there, to = now.bodies.get(name, (0, 0))
            if raw[start:end] != over[there:to]:
                raise BuildError("%s in %s does not read back as it was, so it is not "
                                 "safe to put on a disc." % (name, rel))
    shutil.copyfile(made, live)
    _say(log, "  %s: %d cymbal gems on each of its %d drum tracks, and it reads back clean"
              % (os.path.basename(rel), len(_gems()), len(drums)))


def _meshes(settings, log=None):
    for rel in SCENES:
        _scene(settings, rel, log=log)


def _rows(text):
    return re.compile(r"\s+".join(re.escape(word) for word in text.split()))


def _edit(settings, rel, edits, what, within=None):
    dtab = settings.tool("dtab")
    live = os.path.join(settings.ark_build, *rel.split("/"))
    if not os.path.exists(live):
        raise BuildError("%s is not in the unpacked game, so the cymbals cannot be "
                         "drawn. Is that folder a Deluxe PS2 release?" % rel)
    work = settings.work_dir("prodrums")
    stem = os.path.join(work, os.path.basename(rel))

    def convert(step, args):
        if os.path.exists(args[-1]):
            os.remove(args[-1])
        r = proc.run([dtab] + args, capture_output=True, text=True)
        if not os.path.exists(args[-1]):
            raise BuildError("Could not %s %s: %s"
                             % (step, what, (r.stderr or r.stdout).strip()[:200]))

    convert("decrypt", ["-d", live, stem + ".plain"])
    convert("read", ["-a", stem + ".plain", stem + ".dta"])
    with open(stem + ".dta", encoding="latin-1", errors="replace") as fp:
        before = fp.read()

    head = found = sep = tail = ""
    body = before
    if within:
        opens, closes = within
        head, found, rest = before.partition(opens)
        body, sep, tail = rest.partition(closes)
        if not (found and sep):
            raise BuildError("%s is not laid out the way this expects, so the cymbals "
                             "cannot be drawn." % what.capitalize())
    for old, new in edits:
        spots = _rows(old).findall(body)
        if len(spots) != 1:
            raise BuildError("Expected one %s in %s, found %d."
                             % (" ".join(old.split())[:60], what, len(spots)))
        body = body.replace(spots[0], new)
    after = head + found + body + sep + tail

    with open(stem + " edited.dta", "w", encoding="latin-1", errors="replace") as fp:
        fp.write(after)
    convert("compile", ["-b", stem + " edited.dta", stem + ".built"])
    convert("encrypt", ["-e", stem + ".built", stem + ".out"])
    convert("check", ["-d", stem + ".out", stem + " back.dtb"])
    convert("check", ["-a", stem + " back.dtb", stem + " back.dta"])
    with open(stem + " back.dta", encoding="latin-1", errors="replace") as fp:
        again = fp.read()
    if again.split() != after.split():
        raise BuildError("The edit to %s does not read back as it was written, so it is "
                         "not safe to put on a disc." % what)
    shutil.copyfile(stem + ".out", live)


ROWS = 0x69B0A0
ORDINARY, STAR, UNISON, TOM = 0, 8, 16, 40

FIRST_CYMBAL_LANE = 2

PICK = 0x3D588C
PICK_OUT = 0x3D5940
PICK_WAS = "59a5daa19223bc0c606c7de1ec27489ab8764a0c"

PICK_CODE = """
    daddu a0, s2, zero
    jal   0x3d5da0                 ; is this note an overdrive one at all
    daddu a1, s4, zero
    bnez  v0, pads
    daddu a0, s2, zero
    ori   a2, sp, 4
    jal   0x3d5bd8                 ; and is it inside an overdrive phrase
    daddu a1, s4, zero
    beqz  v0, pads
    lui   s0, %(high)#x
    addiu s0, s0, %(unison)d       ; from the unison row
    lw    s7, 4(sp)
    addiu s1, zero, %(back)d       ; a tom moves back to the star row
    b     both
    sltiu s7, s7, 1                ; and so does anything in a phrase of its own
pads:
    lui   s0, %(high)#x
    addiu s0, s0, %(ordinary)d     ; from the ordinary row
    addiu s1, zero, %(along)d      ; a tom moves along to the tom row
    daddu s7, zero, zero
both:
    jal   0x3db720                 ; is this a drum track
    lw    a0, 4(s2)
    beqz  v0, pick
    lw    t0, 0(s3)
    addu  t0, t0, s5
    lbu   s2, 0xc(t0)              ; the lanes this note is played on
    srl   s2, s2, %(first)d        ; the kick and the snare hold no cymbal, so drop them
    andi  s2, s2, %(cymbals)d      ; and nothing above the lanes that can is a lane at all
    addiu s3, zero, %(first)d      ; start from the first lane that can
lane:
    andi  v0, s2, 1
    beqz  v0, next                 ; this lane is not one of the ones played
    srl   s2, s2, 1
    lw    a0, 0x45f0(fp)           ; the chart, which the game keeps to hand here
    daddu a1, s3, zero
    daddu a3, s3, zero             ; the lane, which the chart is asked for twice over
    jal   0x1a3758                 ; does the chart call that lane a tom here
    daddu a2, s6, zero
    beqz  v0, pick                 ; one cymbal in the note and the note draws cymbals
    daddu s7, v0, zero             ; every lane so far says tom, and that stands if all do
next:
    bnez  s2, lane                 ; more lanes left to ask about
    addiu s3, s3, 1
pick:
    beql  s7, zero, take
    daddu s1, zero, zero           ; not a tom, so stay on the row we came in with
take:
    addu  v0, s0, s1
    b     %(out)#x
    lw    v0, 0(v0)
""" % {"high": mips.halves(ROWS)[0],
       "ordinary": mips.halves(ROWS + ORDINARY)[1],
       "unison": mips.halves(ROWS + UNISON)[1],
       "back": STAR - UNISON,
       "along": TOM - ORDINARY,
       "first": FIRST_CYMBAL_LANE,
       "cymbals": (1 << len(LANES)) - 1,
       "out": PICK_OUT}


WRONG_ELF = ("%s does not hold the code this knows how to rewrite, so the cymbals cannot be "
             "told apart inside an overdrive phrase. That code was worked out against the "
             "Deluxe PS2 release's own executable.")


def trouble(settings):
    try:
        base = settings.base_elf()
    except Exception:
        return None
    try:
        was = mips.Executable(base).read(PICK, PICK_OUT - PICK)
    except (BuildError, OSError):
        return WRONG_ELF % os.path.basename(base)
    if hashlib.sha1(was).hexdigest() != PICK_WAS:
        return WRONG_ELF % os.path.basename(base)
    return None


def _overdrive(settings, log=None):
    base = settings.base_elf()
    elf = mips.Executable(base)
    was = elf.read(PICK, PICK_OUT - PICK)
    if hashlib.sha1(was).hexdigest() != PICK_WAS:
        raise BuildError(WRONG_ELF % os.path.basename(base))
    code = mips.assemble(PICK_CODE, PICK)
    if len(code) > len(was):
        raise BuildError("The rewritten code is %d instructions and there is room for %d."
                         % (len(code) // 4, len(was) // 4))
    elf.write(PICK, code + b"\x00" * (len(was) - len(code)))
    elf.save(os.path.join(settings.elf_out, os.path.basename(base)))
    _say(log, "  the executable: %d instructions rewritten, so an overdrive cymbal draws the "
              "unison row and an overdrive tom the star row" % (len(code) // 4))


def clear(settings):
    shutil.rmtree(settings.elf_out, ignore_errors=True)


def _block():
    made = "".join(LANE_SCRIPT % {"widget": widget, "from": copies, "mesh": mesh}
                   for widget, copies, mesh in _widgets())
    return SCRIPT % {"mesh": CYMBAL % LANES[0], "lanes": made}


def _unison(colour):
    return ("(tom drum_%s.wid) (star drum_star.wid) (unison drum_star.wid)" % colour,
            "(tom drum_%s.wid)\n  (star drum_star.wid)\n  (unison %s)"
            % (colour, STYLE_WIDGET))


def apply(settings, log=None):
    _say(log, "cymbals onto a gem of their own, so shape says cymbal and the toms keep "
              "their pads:")
    _meshes(settings, log=log)
    _overdrive(settings, log=log)
    _edit(settings, PANEL, ((HOOK, HOOK[:-1] + _block() + ")"),),
          "the track panel")
    _say(log, "  the panel makes %d cymbal widgets as a song loads" % len(_widgets()))
    _edit(settings, TABLE,
          tuple(("(normal drum_%s.wid)" % lane, "(normal %s)" % (WIDGET % lane))
                for lane in LANES) + tuple(_unison(lane) for lane in LANES),
          "the gem table", within=RIGHTY)
    _say(log, "  right-handed kit: %d lanes draw a cymbal for a cymbal, in overdrive too"
              % len(LANES))
    mirrored = [LEFTY_GEMS[lane] for lane in LANES]
    _edit(settings, TABLE,
          tuple(("(normal drum_%s.wid)" % colour, "(normal %s)" % (WIDGET % colour))
                for colour in mirrored) + tuple(_unison(colour) for colour in mirrored),
          "the gem table", within=LEFTY)
    _say(log, "  left-handed kit: the same three lanes of the chart, drawn with the %s gems "
              "this kit mirrors them onto" % ", ".join(mirrored))
