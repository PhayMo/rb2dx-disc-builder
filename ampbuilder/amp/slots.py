import os

SONGS = (
    "pod", "garbage", "baseline", "shades_of_blue", "logan7",
    "rundmc", "baldwinbros", "weezer", "bowie", "supersprode",
    "pink", "paparoach", "mekon", "rockit", "rockstar",
    "house", "bt", "manchild", "slipknot", "gedgrimes",
    "blink182", "dieselboy", "outthebox", "drumnbass", "komputer",
)

ARENAS = (
    ("Neotropolis", ("pod", "garbage", "baseline", "shades_of_blue", "logan7")),
    ("Factory", ("rundmc", "baldwinbros", "weezer", "bowie", "supersprode")),
    ("Dark Metropolis", ("pink", "paparoach", "mekon", "rockit", "rockstar")),
    ("Power Source", ("house", "bt", "manchild", "slipknot", "gedgrimes")),
    ("Wasteland", ("blink182", "dieselboy", "outthebox", "drumnbass", "komputer")),
)

RETAIL = {
    "pod": ("Boom", "P.O.D. vs. TCM"),
    "garbage": ("Cherry Lips", "Garbage"),
    "baseline": ("Baseline", "Quarashi"),
    "shades_of_blue": ("Shades of Blue", "Chris Child"),
    "logan7": ("Saturday Night", "Logan 7"),
    "rundmc": ("King of Rock", "Run-DMC"),
    "baldwinbros": ("Urban Tumbleweed", "The Baldwin Brothers"),
    "weezer": ("Dope Nose", "Weezer"),
    "bowie": ("Everyone Says Hi", "David Bowie"),
    "supersprode": ("Super-Sprode", "Freezepop"),
    "pink": ("Respect", "Pink"),
    "paparoach": ("M-80", "Papa Roach"),
    "mekon": ("What's Going On?", "Mekon"),
    "rockit": ("Rockit 2.002", "Herbie Hancock"),
    "rockstar": ("Rockstar", "The Production Club"),
    "house": ("Cool Baby", "DJ HMX"),
    "bt": ("Kimosabe", "BT"),
    "manchild": ("Nitro Narcosis", "Manchild"),
    "slipknot": ("I Am Hated", "Slipknot"),
    "gedgrimes": ("Push", "Game Boyz"),
    "blink182": ("The Rock Show", "Blink-182"),
    "dieselboy": ("Subculture", "Dieselboy"),
    "outthebox": ("Out the Box", "Akrobatik & Symbion"),
    "drumnbass": ("Synthesized", "Symbion Project"),
    "komputer": ("Robot Rockerz", "Komputer Kontroller"),
}


def fill(paths):
    used = list(paths)[:len(SONGS)]
    return (
        {slot: folder for slot, folder in zip(SONGS, used)},
        max(0, len(paths) - len(SONGS)),
    )


def fill_open(paths, taken=None):
    current = {}
    used = set()
    for slot, folder in (taken or {}).items():
        if slot not in SONGS or not folder:
            continue
        current[slot] = folder
        used.add(os.path.normcase(os.path.normpath(folder)))
    fresh = []
    for path in paths:
        key = os.path.normcase(os.path.normpath(path))
        if key in used:
            continue
        used.add(key)
        fresh.append(path)
    empty = [slot for slot in SONGS if slot not in current]
    for slot, folder in zip(empty, fresh):
        current[slot] = folder
    return current, max(0, len(fresh) - len(empty))


def require(name):
    slot = name.lower()
    if slot not in SONGS:
        raise ValueError(
            "%s is not one of the 25 songs a custom can replace. "
            "Those are: %s" % (name, ", ".join(SONGS)))
    return slot
