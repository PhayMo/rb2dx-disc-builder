import collections
import os
import shutil

from . import proc
from .errors import BuildError

SCRIPT = "dx/ui/gen/dx_init.dtb"

GAME = "the game's own"
DELUXE = "added by Deluxe"

SAVING = "saving"
ACHIEVEMENTS = "achievements"
ONLINE = "online play"

Modifier = collections.namedtuple(
    "Modifier",
    "name label whose note costs on_deactivates on_activates off_deactivates")

CATALOGUE = (
    Modifier("mod_nofail", "No Fail Mode", GAME,
             "Never fail out of a song!", (), (), (), ()),
    Modifier("mod_doublespeed", "Breakneck Speed", GAME,
             "Increase the scrolling speed of instrument tracks!", (), (), (), ()),
    Modifier("mod_nohud", "Performance Mode", GAME,
             "Play the game without a track!",
             (), ("mod_blackvenue",), (), ("mod_fakejuke",)),
    Modifier("mod_unlockall", "Unlock All Songs", GAME,
             "Unlock every song in the game!",
             (SAVING, ACHIEVEMENTS), (), (), ()),
    Modifier("mod_blackvenue", "Black Background", DELUXE,
             "Completely black background in-game. Good for focus.",
             (), ("mod_nohud",), (), ()),
    Modifier("mod_songtitle", "Song Title Always On", DELUXE,
             "Recommended for streamers", (), (), (), ()),
    Modifier("mod_staticfills", "Legacy Drum Fills", DELUXE,
             "I just really like not hitting all of the notes okay?",
             (), (), (), ()),
    Modifier("mod_padguitar", "Pad is Guitar", DELUXE,
             "Good ol' fashioned 5 fret pad play", (), ("mod_paddrum",), (), ()),
    Modifier("mod_paddrum", "Pad is Drum", DELUXE,
             "Good ol' fashioned 4 lane pad play", (), ("mod_padguitar",), (), ()),
    Modifier("mod_calibration", "Calibration Mode", DELUXE,
             "Drastically shrinks the hit window to assist with calibration",
             (), (), (), ()),
    Modifier("mod_auto_play", "Autoplay", DELUXE,
             "Ruin the leaderboards and your credibility all at once!",
             (SAVING, ACHIEVEMENTS, ONLINE), ("mod_staticfills",), (),
             ("mod_fakejuke",)),
    Modifier("mod_fakejuke", "Jukebox Mode", DELUXE,
             "Watch your band rock out!",
             (SAVING, ACHIEVEMENTS, ONLINE), (),
             ("mod_auto_play", "mod_nohud"), ("mod_auto_play", "mod_nohud")),
)

BY_NAME = {mod.name: mod for mod in CATALOGUE}


def _say(log, text):
    if log:
        log(text)


def known(names):
    wanted = set(names or ())
    return [mod.name for mod in CATALOGUE if mod.name in wanted]


def label(name):
    mod = BY_NAME.get(name)
    return mod.label if mod else name


def outcome(names):
    on = []
    notes = []

    def activate(name, by=None):
        mod = BY_NAME.get(name)
        if mod is None or name in on:
            return
        on.append(name)
        if by:
            notes.append("%s brings %s on as well" % (label(by), label(name)))
        for other in mod.on_deactivates:
            deactivate(other, name)
        for other in mod.on_activates:
            activate(other, name)

    def deactivate(name, by):
        if name not in on:
            return
        on.remove(name)
        notes.append("%s switches %s off again" % (label(by), label(name)))
        for other in BY_NAME[name].off_deactivates:
            deactivate(other, name)

    for name in known(names):
        activate(name)
    return [mod.name for mod in CATALOGUE if mod.name in on], notes


def _block(names):
    calls = "\n".join(" {modifier_mgr activate_modifier %s}" % name
                      for name in names)
    return "{if\n {exists modifier_mgr}\n%s}\n" % calls


def apply(settings, log=None):
    names = known(settings.modifiers)
    if not names:
        return
    dtab = settings.tool("dtab")
    live = os.path.join(settings.ark_build, *SCRIPT.split("/"))
    if not os.path.exists(live):
        raise BuildError("%s is not in the unpacked game, so the modifiers cannot be "
                         "switched on. Is that folder a Deluxe PS2 release?" % SCRIPT)
    work = settings.work_dir("modifiers")

    def convert(step, args):
        if os.path.exists(args[-1]):
            os.remove(args[-1])
        r = proc.run([dtab] + args, capture_output=True, text=True)
        if not os.path.exists(args[-1]):
            raise BuildError("Could not %s the startup script: %s"
                             % (step, (r.stderr or r.stdout).strip()[:200]))

    plain = os.path.join(work, "dx_init.dtb")
    text_path = os.path.join(work, "dx_init.dta")
    convert("decrypt", ["-d", live, plain])
    convert("read", ["-a", plain, text_path])
    with open(text_path, encoding="latin-1", errors="replace") as fp:
        before = fp.read()
    if "activate_modifier" not in before:
        raise BuildError("%s does not look like Deluxe's startup script - nothing in "
                         "it switches a modifier on - so the modifiers cannot be set."
                         % SCRIPT)

    after = before.rstrip("\n") + "\n" + _block(names)
    edited = os.path.join(work, "dx_init edited.dta")
    with open(edited, "w", encoding="latin-1", errors="replace") as fp:
        fp.write(after)
    built = os.path.join(work, "dx_init built.dtb")
    ship = os.path.join(work, "dx_init.out")
    convert("compile", ["-b", edited, built])
    convert("encrypt", ["-e", built, ship])

    back_plain = os.path.join(work, "dx_init back.dtb")
    back_text = os.path.join(work, "dx_init back.dta")
    convert("check", ["-d", ship, back_plain])
    convert("check", ["-a", back_plain, back_text])
    with open(back_text, encoding="latin-1", errors="replace") as fp:
        again = fp.read()
    if again.split() != after.split():
        raise BuildError("The edited startup script does not read back as it was "
                         "written, so it is not safe to put on a disc.")

    shutil.copyfile(ship, live)
    _say(log, "switched on as the game starts: %s"
              % ", ".join(label(name) for name in names))
    ends_on, notes = outcome(names)
    for line in notes:
        _say(log, "  " + line)
    if notes:
        _say(log, "  so the disc starts with %s"
                  % ", ".join(label(name) for name in ends_on))
