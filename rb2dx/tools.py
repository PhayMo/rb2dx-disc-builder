import glob
import json
import os
import shutil
import ssl
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from . import proc

USER_AGENT = "rb2dxbuilder"

GAMES = (("rb2", "Rock Band 2"), ("amp", "Amplitude"), ("ds", "RB3 DS"),
         ("rbu", "Unplugged"))
GAME_NAMES = dict(GAMES)

PACKAGES = ("mido", "numpy", "miniaudio")


class Tool:
    def __init__(self, key, exe, purpose, source, finders=(), probe=None,
                 manual=None, games=("rb2",), detect=None, optional=()):
        self.key = key
        self.exe = exe
        self.purpose = purpose
        self.source = source
        self.finders = tuple(finders)
        self.probe = [exe] if probe is None else (probe or [])
        self.manual = manual
        self.games = tuple(games)
        self.optional = tuple(optional)
        self.detect = (lambda: shutil.which(exe)) if detect is None else detect

    @property
    def downloadable(self):
        return bool(self.finders)


def _spare_certificates():
    try:
        import certifi
    except ImportError:
        return None
    return ssl.create_default_context(cafile=certifi.where())


def _open(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.URLError as exc:
        spare = None
        if isinstance(getattr(exc, "reason", None), ssl.SSLCertVerificationError):
            spare = _spare_certificates()
        if spare is None:
            raise
        return urllib.request.urlopen(req, timeout=timeout, context=spare)


def _get_json(url):
    with _open(url, 60) as fp:
        return json.load(fp)


def _github_asset(repo, match):
    data = _get_json("https://api.github.com/repos/%s/releases" % repo)
    for release in data:
        for asset in release.get("assets", []):
            if match(asset["name"].lower()):
                return asset["browser_download_url"]
    return None


def _ffmpeg_url():
    return "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"


def _ffmpeg_mirror():
    return _github_asset("GyanD/codexffmpeg",
                         lambda n: n.endswith("essentials_build.zip"))


def _onyx_url():
    return _github_asset("mtolly/onyx",
                         lambda n: "command-line" in n and "windows" in n
                         and n.endswith(".zip"))


def _mackiloha_url():
    return _github_asset("PikminGuts92/Mackiloha",
                         lambda n: "win" in n and n.endswith(".zip"))


def _dtab_url():
    return _github_asset("mtolly/dtab",
                         lambda n: "windows" in n and n.endswith(".zip"))


def _mid2rbu_url():
    branch = _get_json("https://api.github.com/repos/maodus/mid2rbu").get(
        "default_branch") or "main"
    return "https://github.com/maodus/mid2rbu/archive/refs/heads/%s.zip" % branch


def _node_url():
    for release in _get_json("https://nodejs.org/dist/index.json"):
        if release.get("lts") and "win-x64-zip" in release.get("files", ()):
            version = release["version"]
            return "https://nodejs.org/dist/%s/node-%s-win-x64.zip" % (version,
                                                                      version)
    return None


def _installed_node():
    return shutil.which("node.exe") or _existing(os.path.join(
        os.environ.get("ProgramFiles", r"C:\Program Files"), "nodejs",
        "node.exe"))


def _installed_python():
    base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Python")
    for version in ("Python313", "Python312", "Python311"):
        found = _existing(os.path.join(base, version, "python.exe"))
        if found:
            return found
    return None


def _existing(path):
    return path if os.path.isfile(path) else None


CATALOG = [
    Tool("ffmpeg", "ffmpeg.exe",
         "Mixes stems and encodes video. Amplitude uses it to cut songs and "
         "draw the song-select name; RB3 DS and Unplugged to decode audio.",
         "gyan.dev FFmpeg build", (_ffmpeg_url, _ffmpeg_mirror), ["-version"],
         games=("rb2", "amp", "ds", "rbu")),
    Tool("ffprobe", "ffprobe.exe",
         "Reads durations and stream details from the source audio.",
         "gyan.dev FFmpeg build", (_ffmpeg_url, _ffmpeg_mirror), ["-version"]),
    Tool("onyx", "onyx.exe",
         "Converts charts and ranks for Rock Band 2. Amplitude uses it "
         "to read and write the song list.",
         "Onyx Music Game Toolkit", (_onyx_url,), ["--help"],
         games=("rb2", "amp", "rbu")),
    Tool("arkhelper", "arkhelper.exe",
         "Unpacks and repacks the game's MAIN archive.",
         "Mackiloha", (_mackiloha_url,), ["--help"]),
    Tool("dtab", "dtab.exe",
         "Compiles and encrypts the song list the game reads.",
         "dtab by mtolly", (_dtab_url,), ["--help"]),
    Tool("superfreq", "superfreq.exe",
         "Converts album art to the PS2's paletted texture format.",
         "Mackiloha", (_mackiloha_url,), ["--help"]),
    Tool("ps2str", "ps2str.exe",
         "Muxes the video and audio into the .pss streams the game plays.",
         "Sony PS2 SDK (you must supply this)", (),
         manual="ps2str is part of Sony's PS2 development kit and cannot be "
                "distributed, so point at your own copy of ps2str.exe."),
    Tool("at3tool", "at3tool.exe",
         "Encodes each Unplugged track to ATRAC3. Needs msvcr71.dll beside it.",
         "Sony PSP SDK (you must supply this)", (), False, games=("rbu",),
         manual="at3tool is part of Sony's PSP development kit and cannot be "
                "distributed, so point at your own copy of at3tool.exe."),
    Tool("mid2rbu", "mid2rbu.py",
         "Turns a Rock Band MIDI chart into an Unplugged chart.",
         "github.com/maodus/mid2rbu", (_mid2rbu_url,), False, games=("rbu",)),
    Tool("python", "python.exe",
         "Runs Pocket Encore's scripts and mid2rbu (Python 3.11 or newer).",
         "python.org (install it yourself)", (), ["--version"], games=("rbu",),
         detect=_installed_python,
         manual="Install Python 3.11 or newer from python.org, or point at "
                "your own python.exe."),
    Tool("node", "node.exe",
         "Runs Pocket Encore, which converts the songs for Unplugged. RB3 DS "
         "needs it only to import finished Unplugged folders.",
         "nodejs.org portable build", (_node_url,), ["--version"],
         games=("rbu", "ds"), detect=_installed_node, optional=("ds",)),
]

BY_KEY = {t.key: t for t in CATALOG}


def validate(tool, path):
    if not path or not os.path.isfile(path):
        return False, "not found"
    if os.path.basename(path).lower() != tool.exe:
        return False, "expected %s" % tool.exe
    if not tool.probe:
        return True, "found"
    try:
        r = proc.run([path] + tool.probe, capture_output=True, text=True,
                     timeout=90)
    except OSError as exc:
        return False, "will not run: %s" % exc
    except subprocess.TimeoutExpired:
        return False, "did not respond"
    if not ((r.stdout or "") + (r.stderr or "")).strip():
        return False, "ran but printed nothing"
    return True, "ready"


def for_game(game=None):
    return [t for t in CATALOG if game is None or
            (game in t.games and game not in t.optional)]


def used_by(tool):
    return ", ".join(GAME_NAMES[g] + (" (optional)" if g in tool.optional else "")
                     for g in tool.games)


def check_all(settings, game=None, paths=None):
    paths = settings.tools if paths is None else paths
    out = []
    for tool in for_game(game):
        path = paths.get(tool.key, "")
        ok, detail = validate(tool, path)
        out.append((tool, path, ok, detail))
    return out


def find_local(settings, keys=None):
    found = {}
    for key in missing(settings) if keys is None else keys:
        tool = BY_KEY[key]
        try:
            path = tool.detect()
        except OSError:
            path = None
        if path and validate(tool, path)[0]:
            found[tool.key] = os.path.normpath(path)
    return found


def packages_state(python):
    if not validate(BY_KEY["python"], python)[0]:
        return False, "needs Python first"
    try:
        r = proc.run([python, "-I", "-c", "import " + ",".join(PACKAGES)],
                     capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, "could not check: %s" % exc
    return (True, "installed") if r.returncode == 0 else (False, "missing")


def install_packages(settings):
    python = settings.tools.get("python", "")
    if not validate(BY_KEY["python"], python)[0]:
        raise ToolError("Set up Python first.")
    r = proc.run([python, "-m", "pip", "install"] + list(PACKAGES),
                 capture_output=True, text=True, timeout=1800)
    if r.returncode:
        raise ToolError("pip could not install %s:\n%s" % (
            ", ".join(PACKAGES), ((r.stdout or "") + (r.stderr or ""))[-800:]))


def find_in(root, exe):
    hits = glob.glob(os.path.join(root, "**", exe), recursive=True)
    hits.sort(key=lambda p: (p.count(os.sep), len(p)))
    return hits[0] if hits else None


def site_of(url):
    return urllib.parse.urlsplit(url).netloc or url


def why_failed(exc):
    reason = getattr(exc, "reason", None) or exc
    if isinstance(reason, ssl.SSLCertVerificationError):
        return ("its certificate was refused (%s), which is either for the site "
                "to put right or this machine's clock being wrong"
                % (getattr(reason, "verify_message", None) or reason))
    return str(reason) or type(exc).__name__


def fetch(url, archive, progress=None):
    with _open(url, 120) as src:
        total = int(src.headers.get("Content-Length") or 0)
        done = 0
        with open(archive, "wb") as fp:
            while True:
                chunk = src.read(1 << 18)
                if not chunk:
                    break
                fp.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)


def download(tool, settings, progress=None, status=None):
    if not tool.downloadable:
        raise ToolError(tool.manual or "%s must be supplied by hand." % tool.key)

    dest = os.path.join(settings.downloads, tool.key)
    archive = os.path.join(settings.downloads, "%s.zip" % tool.key)
    trouble = []
    for finder in tool.finders:
        try:
            url = finder()
        except Exception as exc:
            trouble.append("could not ask for a link: %s" % why_failed(exc))
            continue
        if not url:
            trouble.append("no download offered")
            continue
        if trouble and status:
            status("Trying %s instead ..." % site_of(url))
        try:
            fetch(url, archive, progress)
            break
        except Exception as exc:
            trouble.append("%s: %s" % (site_of(url), why_failed(exc)))
    else:
        raise ToolError("Could not download %s (%s). You can fetch it yourself "
                        "from %s and use Locate instead."
                        % (tool.key, "; ".join(trouble), tool.source))

    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest, exist_ok=True)
    try:
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(dest)
    except (zipfile.BadZipFile, OSError) as exc:
        raise ToolError("The %s download could not be unpacked (%s)."
                        % (tool.key, exc))
    finally:
        if os.path.exists(archive):
            os.remove(archive)

    found = find_in(dest, tool.exe)
    if not found:
        raise ToolError("%s was downloaded but %s was not inside it."
                        % (tool.key, tool.exe))
    return found


def install(keys, settings, progress=None, status=None):
    for key in keys:
        tool = BY_KEY[key]
        if not tool.downloadable:
            continue
        ok, _ = validate(tool, settings.tools.get(key, ""))
        if ok:
            continue
        if status:
            status("Downloading %s ..." % tool.key)
        path = download(tool, settings, progress, status)
        settings.tools[tool.key] = path

        dest = os.path.join(settings.downloads, tool.key)
        for other in CATALOG:
            if other.key == tool.key or settings.tools.get(other.key):
                continue
            if other.source == tool.source:
                sibling = find_in(dest, other.exe)
                if sibling:
                    settings.tools[other.key] = sibling
                    if status:
                        status("Found %s in the same download." % other.exe)
    settings.save()


def missing(settings, game=None):
    return [t.key for t, _, ok, _ in check_all(settings, game) if not ok]


class ToolError(Exception):
    pass
