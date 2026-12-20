"""appglass core: environment, safety guard, colours, levels, state and commands.

Every write goes through a plan: families describe what they want written
(``Ctx.write_owned``, ``Ctx.edit_text``, ``Ctx.merge_json``), the core checks
every target against the sandbox guard and the ownership rules, and only then
writes. ``state.json`` records each file created and each pre-existing file
modified (original bytes saved under ``backup/``), so ``remove`` can put the
tree back byte-identical.
"""

import argparse
import contextlib
import errno
import fcntl
import hashlib
import importlib
import json
import os
import pkgutil
import re
import shutil
import stat
import subprocess
import sys
import time

STATE_VERSION = 1
DEFAULT_CONTENT = 0.60
BAR_MIN = 0.65
CORE_OWNERS = ("niri", "hook", "settings")
_HEX = re.compile(r"^#?([0-9a-fA-F]{6})([0-9a-fA-F]{2})?$")


# ---------------------------------------------------------------- errors

class AppglassError(Exception):
    exit_code = 1


class SandboxViolation(AppglassError):
    exit_code = 2


class LostState(AppglassError):
    """state.json is gone but appglass files, or the originals of the files
    it changed, are still there: nothing is saved over that."""


class Conflict(AppglassError):
    """A target exists, is not ours and cannot be merged safely: skip the owner."""


# remove --if-gone: FILE is there (again), nothing was done. EventRemove's
# 3 never comes from remove (a command the user typed, no event)
EXIT_KEPT = 3
SWEEP_GRACE = 4.0


def _seconds(text, default):
    try:
        v = float(text)
    except (TypeError, ValueError):
        return default
    return v if 0 <= v <= 600 else default


class EventRemove(AppglassError):
    """An event run (the plugin's sync, the hook, the path units, doctor,
    status) reached what reverts, removes or forgets a file: S6 says only a
    command the user typed, or the user's own switch, does that."""
    exit_code = 3


# ---------------------------------------------------------------- colour helpers

def norm_hex(value):
    """'#AABBCC' / 'aabbcc' / '#aabbccdd' -> '#aabbcc' (alpha dropped)."""
    m = _HEX.match(str(value).strip())
    if not m:
        raise ValueError("not a hex colour: %r" % (value,))
    return "#" + m.group(1).lower()


def hex_to_rgb(value):
    h = norm_hex(value)[1:]
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def rgb_to_hex(rgb):
    return "#" + "".join("%02x" % max(0, min(255, int(round(c)))) for c in rgb)


def alpha8(a):
    """0.60 -> 153."""
    return int(round(255 * max(0.0, min(1.0, float(a)))))


def alpha_hex(a):
    """0.60 -> '99' (two hex digits, for #rrggbbaa)."""
    return "%02x" % alpha8(a)


def rgba(hex_colour, a):
    """CSS rgba(): rgba('#101418', 0.6) -> 'rgba(16, 20, 24, 0.60)'."""
    r, g, b = hex_to_rgb(hex_colour)
    return "rgba(%d, %d, %d, %s)" % (r, g, b, fmt_alpha(a))


def fmt_alpha(a):
    s = "%.3f" % float(a)
    s = s.rstrip("0")
    if s.endswith("."):
        s += "0"
    if len(s.split(".")[1]) < 2:
        s += "0"
    return s


def mix(a, b, t):
    """Blend hex a toward hex b by t (0..1), in sRGB."""
    ra, rb = hex_to_rgb(a), hex_to_rgb(b)
    return rgb_to_hex(tuple(ra[i] + (rb[i] - ra[i]) * t for i in range(3)))


def scale(hex_colour, f):
    return rgb_to_hex(tuple(c * f for c in hex_to_rgb(hex_colour)))


def _lin(c):
    c /= 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(rgb):
    if isinstance(rgb, str):
        rgb = hex_to_rgb(rgb)
    r, g, b = (_lin(x) for x in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def glass_range(bg_hex, alpha):
    """Luminance range of a glass pixel (bg at alpha) over any backdrop."""
    bg = hex_to_rgb(bg_hex)
    a = float(alpha)
    over_black = tuple(c * a for c in bg)
    over_white = tuple(c * a + 255 * (1 - a) for c in bg)
    return luminance(over_black), luminance(over_white)


def worst_contrast(fg_hex, bg_hex, alpha):
    """Worst contrast of opaque text fg on the glass, over any backdrop.

    The glass composite lies between "glass over black" and "glass over
    white" (per channel, so in luminance too). Text inside that range can
    meet a backdrop that matches it exactly (contrast 1).
    """
    lo, hi = glass_range(bg_hex, alpha)
    lt = luminance(fg_hex)
    if lt > hi:
        return (lt + 0.05) / (hi + 0.05)
    if lt < lo:
        return (lo + 0.05) / (lt + 0.05)
    return 1.0


# text contrast floor: >= 2:1 with a margin for antialiasing (every family)
TARGET = 2.25


def readable(fg_hex, bg_hex, alpha, target=TARGET):
    """Return fg (or fg moved toward white/black) with worst_contrast >= target.

    The hue is kept by blending in sRGB; the direction is the one that needs
    the smaller change. Already readable colours come back unchanged.
    """
    fg = norm_hex(fg_hex)
    if worst_contrast(fg, bg_hex, alpha) >= target:
        return fg
    best = None
    for end in ("#ffffff", "#000000"):
        for i in range(1, 101):
            c = mix(fg, end, i / 100.0)
            if worst_contrast(c, bg_hex, alpha) >= target:
                if best is None or i < best[0]:
                    best = (i, c)
                break
    if best is None:
        lo, hi = glass_range(bg_hex, alpha)
        return "#ffffff" if (1.05 / (hi + 0.05)) >= ((lo + 0.05) / 0.05) else "#000000"
    return best[1]


# ---------------------------------------------------------------- environment

def _split(v):
    return [x.strip() for x in (v or "").split(",") if x.strip()]


class Env:
    """Paths and switches, all from the environment (XDG defaults per spec)."""

    def __init__(self, environ=None):
        e = dict(os.environ if environ is None else environ)
        self.environ = e
        home = e.get("HOME")
        if not home:
            raise AppglassError("HOME is not set")
        self.home = os.path.abspath(home)

        def xdg(var, default):
            v = e.get(var)
            if v and os.path.isabs(v):
                return os.path.abspath(v)
            return os.path.join(self.home, default)

        self.config_home = xdg("XDG_CONFIG_HOME", ".config")
        self.data_home = xdg("XDG_DATA_HOME", os.path.join(".local", "share"))
        self.state_home = xdg("XDG_STATE_HOME", os.path.join(".local", "state"))
        self.cache_home = xdg("XDG_CACHE_HOME", ".cache")
        if "APPGLASS_SANDBOX" in e and not e["APPGLASS_SANDBOX"].strip():
            # set but empty: a script bug, never "no sandbox"
            raise SandboxViolation("APPGLASS_SANDBOX is set but empty: refusing")
        sb = e.get("APPGLASS_SANDBOX")
        self.sandbox = os.path.realpath(sb) if sb else None
        self.assume_installed = set(_split(e.get("APPGLASS_ASSUME_INSTALLED")))
        self.assume_not_installed = set(_split(e.get("APPGLASS_ASSUME_NOT_INSTALLED")))

    # paths
    def config_path(self, *p):
        return os.path.join(self.config_home, *p)

    def data_path(self, *p):
        return os.path.join(self.data_home, *p)

    def state_path(self, *p):
        return os.path.join(self.state_home, *p)

    def cache_path(self, *p):
        return os.path.join(self.cache_home, *p)

    def home_path(self, *p):
        return os.path.join(self.home, *p)

    @property
    def state_dir(self):
        return self.state_path("appglass")

    def tilde(self, path):
        """'~/x' when path is under HOME, else the absolute path."""
        path = os.path.abspath(path)
        if path.startswith(self.home + os.sep):
            return "~/" + os.path.relpath(path, self.home)
        return path

    # safety guard
    def guard(self, path):
        if self.sandbox is None:
            return
        real = os.path.realpath(path)
        sb = self.sandbox
        if real != sb and not real.startswith(sb + os.sep):
            raise SandboxViolation(
                "APPGLASS_SANDBOX=%s: refusing to write %s" % (sb, path))

    # install detection
    def which(self, cmd):
        return shutil.which(cmd, path=self.environ.get("PATH", os.defpath))

    def run(self, argv, **kw):
        kw.setdefault("env", self.environ)
        kw.setdefault("stdin", subprocess.DEVNULL)
        kw.setdefault("capture_output", True)
        kw.setdefault("text", True)
        return subprocess.run(argv, **kw)


# ---------------------------------------------------------------- colours / levels

class Palette:
    """Matugen roles for the current mode.

    Source order: $XDG_STATE_HOME/appglass/colors.json (rendered by the hook
    template), then $XDG_CACHE_HOME/dms/dms-colors.json (.colors.<mode>).
    """

    def __init__(self, env, warn=None):
        self.env = env
        self.mode = "dark"
        self.colors = {}
        self.source = None
        self.dank16 = None
        self.term16 = None
        self.term16_mtime = None
        warn = warn or (lambda m: None)
        dms = env.cache_path("dms", "dms-colors.json")
        ours = os.path.join(env.state_dir, "colors.json")
        dms_data = _load_json(dms)
        if os.path.exists(ours):
            d = _load_json(ours)
            if isinstance(d, dict) and isinstance(d.get("colors"), dict) and d["colors"]:
                try:
                    self.colors = {k: norm_hex(v) for k, v in d["colors"].items()}
                    self.mode = d.get("mode") if d.get("mode") in ("dark", "light") else "dark"
                    self.source = ours
                    t16 = d.get("dank16term")
                    if isinstance(t16, dict):
                        try:
                            self.term16 = [norm_hex(t16["color%d" % i]) for i in range(16)]
                            self.term16_mtime = os.stat(ours).st_mtime
                        except (KeyError, TypeError, ValueError):
                            self.term16 = None
                except ValueError as ex:
                    warn("ignoring %s: %s" % (ours, ex))
                    self.colors = {}
            else:
                warn("ignoring malformed %s" % ours)
        if not self.colors and isinstance(dms_data, dict):
            mode = dms_data.get("mode") if dms_data.get("mode") in ("dark", "light") else "dark"
            # a hand-edited or half-written file: no object, no colours
            cols = dms_data.get("colors")
            cols = cols.get(mode) if isinstance(cols, dict) else None
            cols = cols if isinstance(cols, dict) else {}
            try:
                self.colors = {k: norm_hex(v) for k, v in cols.items() if isinstance(v, str)}
            except ValueError as ex:
                warn("ignoring %s: %s" % (dms, ex))
                self.colors = {}
            if self.colors:
                self.mode, self.source = mode, dms
        if isinstance(dms_data, dict) and isinstance(dms_data.get("dank16"), dict):
            d16 = dms_data["dank16"]
            try:
                self.dank16 = [norm_hex(d16["color%d" % i][self.mode]) for i in range(16)]
            except (KeyError, TypeError, ValueError):
                self.dank16 = None

    def get(self, role):
        try:
            return self.colors[role]
        except KeyError:
            raise AppglassError("colour role %r not found (source: %s)"
                                % (role, self.source or "none: no DMS colours found"))


class Levels:
    """Alphas per level. content = DMS foregroundLayerTransparency."""

    def __init__(self, content, bar=None):
        c = max(0.0, min(1.0, float(content)))
        self.content = c
        self.bar = max(c, BAR_MIN) if bar is None else max(c, min(1.0, float(bar)))
        self.popup = 1.0
        # alpha a bar must be painted with, on top of the content, to land at `bar`
        self.bar_over_content = 0.0 if c >= 1.0 else (self.bar - c) / (1.0 - c)
        self.content8 = alpha8(self.content)
        self.bar8 = alpha8(self.bar)
        self.popup8 = 255

    @classmethod
    def from_env(cls, env, settings=None):
        """settings.json levels.content wins when set; else the DMS window rule
        opacity (Settings > Window Rules, the global rule with blur), then DMS
        foregroundLayerTransparency, then 0.60. levels.bar overrides the bars."""
        if settings is None:
            from . import settings as _s
            settings = _s.load(env)[0]
        lv = settings.get("levels", {})
        if lv.get("content") is not None:
            return cls(lv["content"], lv.get("bar"))
        v = dms_rule_opacity(env.config_path("niri", "dms", "windowrules.kdl"))
        if v is None:
            s = _load_json(env.config_path("dms", "settings.json"))
            v = DEFAULT_CONTENT
            if isinstance(s, dict) and isinstance(s.get("foregroundLayerTransparency"), (int, float)):
                v = float(s["foregroundLayerTransparency"])
        return cls(v, lv.get("bar"))

    def as_dict(self):
        return {"content": self.content, "bar": self.bar, "popup": self.popup,
                "bar_over_content": round(self.bar_over_content, 4),
                "content8": self.content8, "bar8": self.bar8, "popup8": self.popup8}


def dms_rule_opacity(path):
    """Opacity of the first DMS window rule that has no match and turns the blur on
    (the "Glass blur" rule DMS writes to niri/dms/windowrules.kdl), or None."""
    raw = _read(path)
    if raw is None:
        return None
    text = re.sub(r"//[^\n]*", "", raw.decode("utf-8", "replace"))
    for block in re.split(r"\bwindow-rule\s*\{", text)[1:]:
        if re.search(r"^\s*match\b", block, re.M):
            continue
        if not re.search(r"\bblur\s+true\b", block):
            continue
        m = re.search(r"^\s*opacity\s+([0-9]*\.?[0-9]+)", block, re.M)
        if m:
            return max(0.0, min(1.0, float(m.group(1))))
    return None


def _load_json(path):
    try:
        with open(path, "rb") as f:
            return json.loads(f.read().decode("utf-8"))
    except (OSError, ValueError):
        return None


def _read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def _read_planned(path):
    """_read for a family's plan: a path that exists but cannot be read as a
    file (a directory, mode 000, ...) is a Conflict, not a crash."""
    try:
        return _read(path)
    except OSError as ex:
        if os.path.isdir(path):
            raise Conflict("%s is not a regular file (left untouched)" % path)
        raise Conflict("%s cannot be read (%s); left untouched"
                       % (path, ex.strerror or type(ex).__name__))


# what a dry run plans for an artifact it would build (never written)
BUILD_PENDING = b"\0appglass: built on apply\0"


def sha(data):
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- state

class State:
    def __init__(self, env, lenient=False):
        """lenient: an unreadable state.json gives an empty state flagged
        unreadable (restore, doctor and get still run) that never saves."""
        self.env = env
        self.path = os.path.join(env.state_dir, "state.json")
        self.unreadable = False
        d = _load_json(self.path)
        if not isinstance(d, dict) or d.get("version") != STATE_VERSION:
            if d is not None or os.path.lexists(self.path):
                if not lenient:
                    raise AppglassError("unreadable state %s; refusing to guess. %s"
                                        % (self.path, UNREADABLE_HINT))
                self.unreadable = True
            d = {"version": STATE_VERSION, "owners": {}, "state_parents": []}
        d.setdefault("owners", {})
        d.setdefault("state_parents", [])
        self.data = d
        self.partial = []     # backups a kill cut short (settle): deleted at the next save
        self.settle()
        self.dry = False      # a dry run put records in memory: never saved
        self.save_guard = None  # raises before a save over a lost state
        self.event_guard = None  # raises in an event run (App.no_event)
        self.saved = self.records()  # what the last save (or the load) held
        self._written = None         # the bytes this process last wrote

    def settle(self):
        """A record saved as pending (Engine.commit records a file before it
        writes it) whose write a kill cut: the disk says how far it got. The
        new bytes: the write is done. The old ones: the record as it was
        before (none for a file appglass made or newly backed up: its
        original is on the disk). Anything else is a write cut half way (or
        a backup cut short): the file is marked cut, never the user's edit,
        so remove gives its original back whole (what the cut left saved
        aside) or deletes it when appglass made it, and apply writes it
        again from its original."""
        for o in self.owners.values():
            files = o.get("files") if isinstance(o, dict) else None
            if not isinstance(files, dict):
                continue
            for p, r in list(files.items()):
                pend = r.get("pending") if isinstance(r, dict) else None
                if not isinstance(pend, dict):
                    continue
                try:
                    if os.path.isfile(p):
                        now = sha(_read(p))
                    elif os.path.lexists(p):
                        now = ""
                    else:
                        now = None
                except OSError:
                    continue
                del r["pending"]
                b = r.get("backup")
                if pend.get("prev") is None and isinstance(b, str):
                    try:
                        bb = _read(os.path.join(self.env.state_dir, b))
                    except OSError:
                        bb = None
                    if (bb is None or sha(bb) != r.get("orig_sha256")) \
                            and now == r.get("orig_sha256"):
                        # cut before its original was copied whole: the
                        # original is still the file itself, and the copy
                        # cut short goes at the next save
                        del files[p]
                        if bb is not None and _read(p).startswith(bb):
                            self.partial.append((b, sha(bb)))
                        continue
                if now == pend.get("new"):
                    continue
                if now == pend.get("old"):
                    prev = pend.get("prev")
                    if isinstance(prev, dict):
                        files[p] = prev
                    elif now is None and not os.path.lexists(_tmp_name(p)):
                        # (with its new bytes left beside it, the record
                        # stays: remove takes them out)
                        del files[p]
                    else:
                        r["sha256"] = now
                elif now:
                    # (cut in remove's write: the bytes it wrote over may
                    # hold the user's edits)
                    r["cut"] = "remove" if pend.get("revert") else True

    def _drop_partial(self):
        """The backups settle found cut short (their file still holds the
        original whole): deleted, so no original is left that no record
        names (it would block the next apply and keep the state folder)."""
        named = {r.get("backup") for o in self.owners.values()
                 for r in (o.get("files") or {}).values() if isinstance(r, dict)}
        for b, h in self.partial:
            bp = os.path.join(self.env.state_dir, b)
            # (still the copy cut short, and named by no record again)
            if b not in named and os.path.isfile(bp) and not os.path.islink(bp) \
                    and sha(_read(bp)) == h:
                self.env.guard(bp)
                os.remove(bp)
        self.partial = []

    # what remove needs to give a file back: an event save never changes it
    OWED = ("kind", "how", "backup", "orig_sha256", "adopted")

    def records(self):
        """{(owner, path): what the record owes (OWED)} of every file record,
        and {(owner, None): None} of every owner."""
        out = {}
        for name, o in self.owners.items():
            out[(name, None)] = None
            for p, r in (o.get("files") or {}).items():
                out[(name, p)] = tuple(json.dumps(r.get(k), sort_keys=True)
                                       for k in self.OWED) if isinstance(r, dict) else None
        return out

    @property
    def owners(self):
        return self.data["owners"]

    def owner_of(self, path):
        for name, o in self.owners.items():
            if path in o.get("files", {}):
                return name
        return None

    def families(self):
        return sorted(n for n in self.owners if n not in CORE_OWNERS)

    def save(self):
        if self.dry:
            return
        if self.unreadable:
            raise AppglassError("unreadable state %s; not overwritten. %s"
                                % (self.path, UNREADABLE_HINT))
        if self.save_guard is not None:
            self.save_guard()
        self._drop_partial()
        # S6: an event run never forgets a record the last save held, nor
        # changes what it owes (a dropped backup: no original for remove)
        now = self.records()
        dropped = set(self.saved) - set(now)
        changed = {k for k in set(self.saved) & set(now) if self.saved[k] != now[k]}
        if dropped and self.event_guard is not None:
            self.event_guard("forget %s" % ", ".join(sorted(
                p or "the %s owner" % o for o, p in dropped)))
        if changed and self.event_guard is not None:
            self.event_guard("change the record of %s (%s)" % (
                ", ".join(sorted(p for _, p in changed)), "/".join(self.OWED)))
        env = self.env
        d = env.state_dir
        env.guard(self.path)
        if not os.path.isdir(d):
            created = _missing_dirs(d)
            for p in created:
                env.guard(p)
            os.makedirs(d, exist_ok=True)
            if not self.data["state_parents"]:
                self.data["state_parents"] = created
        data = (json.dumps(self.data, indent=2, sort_keys=True) + "\n").encode()
        if data == self._written and os.path.isfile(self.path):
            # the bytes this run last wrote (commit saves once per planned
            # file): no rewrite, no fsync
            self.saved = now
            return
        _atomic_write(self.path, data)
        self._written = data
        self.saved = now

    def unnamed_backups(self):
        """The originals in backup/ that no record names (a state.json lost
        and made again, a run stopped half way): only the ring knows them."""
        named = {os.path.basename(r["backup"]) for o in self.owners.values()
                 for r in o.get("files", {}).values() if r.get("backup")}
        try:
            names = os.listdir(os.path.join(self.env.state_dir, "backup"))
        except OSError:
            return []
        return sorted(n for n in names if n not in named and BACKUP_NAME.match(n))

    def back_in_place(self, name):
        """The original backup/name is no longer the only copy: the file it
        is the original of (the rescue named it) holds those bytes again."""
        p = (self.data.get("originals") or {}).get(name)
        if not isinstance(p, str):
            u = (self.data.get("untrusted") or {}).get(name)
            p = u.get("path") if isinstance(u, dict) else None
        if not isinstance(p, str):
            return False
        b = _read(os.path.join(self.env.state_dir, "backup", name))
        return b is not None and os.path.isfile(p) and _read(p) == b

    def destroy(self, created=()):
        """Remove the state dir and any parent dirs it created (when empty).
        Kept whole while backup/ holds an original no record names and that
        is not back in place (back_in_place); returns those (else [])."""
        if self.event_guard is not None:
            self.event_guard("take out the state dir")
        d = self.env.state_dir
        kept = [n for n in self.unnamed_backups() if not self.back_in_place(n)]
        if kept:
            return kept
        self.left_in_link = []
        if os.path.islink(d):
            # a link to a folder of the user's: take appglass's own names out
            # of it, keep the link, the folder and anything else in it
            problem = state_link_problem(self.env)
            if problem:
                raise AppglassError("%s: not emptied" % problem)
            real = os.path.realpath(d)
            self.env.guard(real)
            for n in sorted(os.listdir(real)):
                q = os.path.join(real, n)
                if not _state_own_name(n):
                    self.left_in_link.append(n)
                elif n in STATE_DIRS and os.path.isdir(q) and not os.path.islink(q):
                    # inside ring/, backup/ and plain/ only the entries of
                    # appglass's shape go; the folder goes once it is empty
                    for x in sorted(os.listdir(q)):
                        xp = os.path.join(q, x)
                        if not _state_own_entry(n, xp):
                            self.left_in_link.append("%s/%s" % (n, x))
                        elif os.path.isdir(xp) and not os.path.islink(xp):
                            shutil.rmtree(xp)
                        else:
                            os.remove(xp)
                    try:
                        os.rmdir(q)
                    except OSError:
                        pass
                elif os.path.isdir(q) and not os.path.islink(q):
                    self.left_in_link.append(n)
                else:
                    os.remove(q)
        elif os.path.isdir(d):
            self.env.guard(d)
            shutil.rmtree(d)
        from . import engine
        engine.destroy(self.env)      # its detect cache goes with it
        for p in sorted(set(created) | set(self.data.get("state_parents", [])),
                        key=len, reverse=True):
            if p == d:
                continue
            try:
                os.rmdir(p)
            except OSError:
                pass
        return []


# the names appglass makes in its state dir (and their _atomic_write temps)
STATE_NAMES = ("state.json", ".lock", "verify.lock", "colors.json", "engine.json",
               "engine.json.bad", "backup", "ring", "plain")
STATE_DIRS = ("backup", "ring", "plain")
# a ring entry's name (_ring_entry: UTC time, -n on a collision)
RING_NAME = re.compile(r"^\d{8}-\d{6}-\d{6}(-\d+)?$")
BACKUP_NAME = re.compile(r"^[0-9a-f]{16}\.orig(\.damaged)?$")   # .damaged: SET_ASIDE


def _state_own_name(n):
    if n in STATE_NAMES:
        return True
    return n.startswith(".") and n.endswith(".appglass-tmp") \
        and n[1:-len(".appglass-tmp")] in STATE_NAMES


def _state_own_entry(folder, p):
    """p, in the state dir's ring/, backup/ or plain/, has the shape of what
    appglass writes there: a ring entry (its time name), a backup
    <hash>.orig, a plain marker (a file)."""
    n = os.path.basename(p)
    if os.path.islink(p):
        return False
    if folder == "ring":
        return os.path.isdir(p) and bool(RING_NAME.match(n))
    if folder == "backup":
        return os.path.isfile(p) and bool(BACKUP_NAME.match(n))
    return os.path.isfile(p) and not n.startswith(".")


def state_link_problem(env):
    """The state dir is a link appglass must not write through: to nothing,
    to something that is not a folder, or to a base folder (/, HOME, an XDG
    base dir or a parent of one). The text says which, else None."""
    d = env.state_dir
    if not os.path.islink(d):
        return None
    real = os.path.realpath(d)
    if not os.path.exists(real):
        return ("%s is a link to %s, which does not exist (make that folder, or take "
                "the link out)" % (env.tilde(d), env.tilde(real)))
    if not os.path.isdir(real):
        return "%s is a link to %s, which is not a folder" % (env.tilde(d), env.tilde(real))
    bases = {os.path.realpath(x) for x in (env.home, env.config_home, env.data_home,
                                           env.state_home, env.cache_home)}
    under = real.rstrip(os.sep) + os.sep
    if real == os.sep or real in bases or any(b.startswith(under) for b in bases):
        return ("%s is a link to the base folder %s: appglass keeps its state in a "
                "folder of its own (point the link at an empty folder, or take it out)"
                % (env.tilde(d), env.tilde(real)))
    theirs = _names_not_made_here(real)
    if theirs:
        return ("%s is a link to %s, which already holds %s, and appglass has not used "
                "that folder (no .lock, no state.json of appglass's there): appglass would "
                "read, prune or delete them. Point the link at an empty folder of its own, "
                "or take it out" % (env.tilde(d), env.tilde(real), ", ".join(theirs)))
    return None


def _names_not_made_here(real):
    """A folder appglass has not used yet (no .lock: every locked run makes
    it; no readable state.json of appglass's) that already holds names
    appglass would use: those names (else [])."""
    try:
        names = os.listdir(real)
    except OSError:
        return []
    if ".lock" in names:
        return []
    d = _load_json(os.path.join(real, "state.json"))
    if isinstance(d, dict) and d.get("version") == STATE_VERSION:
        return []
    # (verify.lock: a verify makes it before it takes the lock)
    return sorted(n for n in names if _state_own_name(n) and n != "verify.lock")


# ---------------------------------------------------------------- the ring

RING_KEEP = 5
RESCUE_HINT = ("appglass restore puts back the newest saved state.json and files "
               "(appglass restore --list shows the ring, appglass restore <id> picks one); "
               "without a saved one, appglass adopt --rescue saves the appglass files "
               "(appglass doctor lists them) into a new ring entry and records them "
               "again, then apply runs and remove takes appglass's parts out")


UNREADABLE_HINT = ("appglass restore puts back the newest saved state.json and files, and "
                   "keeps the unreadable one in the ring (appglass restore --list shows the "
                   "ring); without a saved one, appglass adopt --rescue keeps the unreadable "
                   "state.json in a new ring entry and records the appglass files on disk "
                   "again (appglass doctor lists them)")


def ring_dir(env):
    return os.path.join(env.state_dir, "ring")


def _ring_seq(env, name):
    """An entry's sequence number (its manifest's seq; 0 for an entry from
    before seq, those sort by their time names)."""
    m = _load_json(os.path.join(ring_dir(env), name, "manifest.json"))
    seq = m.get("seq") if isinstance(m, dict) else None
    return seq if isinstance(seq, int) and not isinstance(seq, bool) else 0


def ring_entries(env):
    """The ring's entries, oldest first: by the sequence number each run
    takes (one more than the ring's highest), never by the clock."""
    d = ring_dir(env)
    try:
        names = os.listdir(d)
    except OSError:
        return []
    names = [n for n in names if os.path.isfile(os.path.join(d, n, "manifest.json"))]
    return sorted(names, key=lambda n: (_ring_seq(env, n), n))


def _missing_dirs(d):
    out = []
    d = os.path.abspath(d)
    while not os.path.isdir(d):
        out.append(d)
        nd = os.path.dirname(d)
        if nd == d:
            break
        d = nd
    return list(reversed(out))


def _write_durable(path, data):
    """Write path, on the disk before it returns (a backup, a ring blob:
    what state.json then names must not be empty after a power loss).
    A new file is private (0600): a copy of a user's file may hold a token
    (the record keeps the original's mode for restore)."""
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def _fsync_dir(d):
    try:
        fd = os.open(d, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _umask():
    """The process umask, read from /proc without setting it."""
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("Umask:"):
                    return int(line.split()[1], 8)
    except (OSError, ValueError, IndexError):
        pass
    return 0o022


def _tmp_name(path):
    """Where _atomic_write puts path's new bytes before the replace."""
    return os.path.join(os.path.dirname(path), ".%s.appglass-tmp" % os.path.basename(path))


def _atomic_write(path, data):
    """Replace path whole: a power loss leaves the old bytes or the new
    ones, never an empty file (state.json, the ring manifest)."""
    tmp = _tmp_name(path)
    _write_durable(tmp, data)
    try:
        st = os.stat(path)
        os.chmod(tmp, st.st_mode & 0o7777)
    except FileNotFoundError:
        os.chmod(tmp, 0o666 & ~_umask())     # a new file: the umask mode, not 0600
    os.replace(tmp, path)
    _fsync_dir(os.path.dirname(path) or ".")


def _mode(path):
    try:
        return stat.S_IMODE(os.stat(path).st_mode)
    except FileNotFoundError:
        return None


def _inplace_write(path, data):
    """Rewrite an existing file without changing its inode (watchers keep it)."""
    if os.path.exists(path):
        with open(path, "r+b") as f:
            f.write(data)
            f.truncate()
    else:
        with open(path, "wb") as f:
            f.write(data)


# ---------------------------------------------------------------- plan / ctx

def _unmerge_json(cur, keys):
    """The JSON object in cur with merge_json's keys put back. A key whose
    value is no longer the one appglass set (the app or user changed it or
    took it out) is left as it is."""
    obj = json.loads(cur.decode("utf-8"))
    if not isinstance(obj, dict):
        raise ValueError("not a JSON object")
    for k, info in keys.items():
        if "set" in info and (k not in obj or obj[k] != info["set"]):
            continue      # changed or taken out since: theirs now
        if info.get("present"):
            obj[k] = info.get("value")
        else:
            obj.pop(k, None)
    return obj


class Op:
    __slots__ = ("kind", "data", "undo", "keys", "meta", "mode")

    def __init__(self, kind, data, undo=None, keys=None, meta=None, mode=None):
        self.kind = kind      # owned | edit | json | retire
        self.data = data      # bytes to write
        self.undo = undo      # edit: fn(text)->text for a diverged remove
        self.keys = keys      # json: {key: {"present": bool, "value": ...}}
        self.meta = meta      # owned: extra record fields (desktop source, artifact stamp)
        self.mode = mode      # owned: permission bits (0o755 for a wrapper script)


class Ctx:
    """What a family's apply(ctx) gets. See appglass/families/__init__.py."""

    def __init__(self, app, owner):
        self.app = app
        self.owner = owner
        self.env = app.env
        self.ops = {}
        self.order = []
        self.messages = []
        self.once = set()       # warn_once keys still true this run
        self.kept_absent = set()  # recorded files the user deleted: left deleted
        # a family with several apps may set this to the niri app-id regexes
        # of the apps it actually configured (default: the module's APP_IDS)
        self.app_ids = None
        # verify.candidate: the plan for the hidden-session check, where the
        # app under check (this key) is routed as if it passed; the others
        # keep the engine's verdict
        self.candidate = None

    def records(self, generic_only=False, plain=False):
        """The detect records the engine routes to this family (adapters.resolve
        gives it as their family, glass): a generic family (GENERIC) glasses
        every one of them, not only the apps it lists. generic_only: only
        the ones it does not list by hand. plain: the ones the engine holds
        opaque instead (a failed check, two failed launches: S7), whose
        launchers go back to the plain app until the next fingerprint."""
        from . import adapters, engine
        g = gate = engine.Gate(self.app)
        if self.candidate:
            def g(r, injected, explicit):
                if r.get("key") == self.candidate:
                    return "glass", None
                return gate(r, injected, explicit)
        out = []
        for r in engine.records(self.app):
            if not r.get("installed") or r.get("nodisplay"):
                continue
            if plain and r.get("key") == self.candidate:
                continue
            route = adapters.resolve(r, self.app.families, self.app.settings, gate=g)
            if route.get("family") == self.owner and (route.get("generic") or not generic_only) \
                    and ((route.get("state") == "opaque") if plain else route["effective"] == "glass"):
                out.append(r)
        return out

    def switched_off(self):
        """The records of this family you switched off (apps.<key>.enabled
        false) whose launcher it still owns: the next apply takes it out."""
        from . import adapters, engine
        g = engine.Gate(self.app)
        out = []
        for r in engine.records(self.app):
            if not r.get("installed") or not r.get("desktop_id"):
                continue
            route = adapters.resolve(r, self.app.families, self.app.settings, gate=g)
            if route.get("family") == self.owner and route.get("state") == "off" \
                    and self.owns(self.data_path("applications", r["desktop_id"])):
                out.append(r)
        return out

    def stale(self):
        """The records of this family updated since their check passed (or
        not checked yet with a launcher of ours on disk) whose launcher it
        still owns: the launcher stays (the wrapper starts the plain app by
        the engine's plain/ marker) and the check record with it, until the
        new check is done."""
        from . import adapters, engine
        g = engine.Gate(self.app)
        out = []
        for r in engine.records(self.app):
            if not r.get("installed") or not r.get("desktop_id") or r.get("nodisplay"):
                continue
            route = adapters.resolve(r, self.app.families, self.app.settings, gate=g)
            if route.get("family") == self.owner and route.get("state") in engine.UNJUDGED \
                    and self.owns(self.data_path("applications", r["desktop_id"])):
                out.append(r)
        return out

    def owns(self, path):
        """This owner wrote path at an earlier apply."""
        return self._record(os.path.abspath(path)) is not None

    # read-only info
    @property
    def mode(self):
        return self.app.palette.mode

    @property
    def levels(self):
        return self.app.levels

    @property
    def settings(self):
        return getattr(self.app, "settings", None) or {}

    @property
    def dank16(self):
        return self.app.palette.dank16

    @property
    def term16(self):
        """(list of 16 hex, mtime) of DMS's terminal palette (dank16term) from
        the hook's colors.json, or (None, None) without the hook."""
        return self.app.palette.term16, self.app.palette.term16_mtime

    def colors(self, role):
        return self.app.palette.get(role)

    alpha_hex = staticmethod(alpha_hex)
    rgba = staticmethod(rgba)
    readable = staticmethod(readable)

    def config_path(self, *p):
        return self.env.config_path(*p)

    def data_path(self, *p):
        return self.env.data_path(*p)

    def state_path(self, *p):
        return self.env.state_path(*p)

    def cache_path(self, *p):
        return self.env.cache_path(*p)

    def home_path(self, *p):
        return self.env.home_path(*p)

    def warn(self, msg):
        self.messages.append(msg)

    def warn_once(self, key, msg):
        """warn() only the first apply in a row that hits ``key``: an apply
        that does not call warn_once(key) forgets it again."""
        if key in self.once:
            return            # already said this run (a family's own wording wins)
        self.once.add(key)
        if key not in self.app.state.owners.get(self.owner, {}).get("warned", []):
            self.warn(msg)

    def read_text(self, path):
        """Current text of path as this plan would leave it (None if absent)."""
        path = os.path.abspath(path)
        if path in self.ops:
            return self.ops[path].data.decode("utf-8")
        if path in self.kept_absent:
            return None
        b = _read_planned(path)
        return None if b is None else b.decode("utf-8", "replace")

    # ownership checks
    def _record(self, path):
        return self.app.state.owners.get(self.owner, {}).get("files", {}).get(path)

    def _check_other_owner(self, path):
        o = self.app.state.owner_of(path)
        if o is not None and o != self.owner:
            raise Conflict("%s is managed by appglass '%s'" % (path, o))

    def changed_since_apply(self, path):
        """True when this owner wrote path before and the user or the app
        changed it since (now or at an earlier apply: sticky), deleting it
        included. edit_text then hands fn the current text (or, deleted,
        leaves it deleted); a family can use this to keep a user's opt-out
        (its part taken out) instead of putting its part back."""
        path = os.path.abspath(path)
        rec = self._record(path)
        if rec is None or rec.get("how") not in ("edit", "json") or rec.get("cut"):
            return False     # (cut: a write a kill stopped, State.settle)
        if rec.get("app_rewrote") or self.deleted_since_apply(path):
            return True
        cur = _read_planned(path)
        return cur is not None and sha(cur) != rec.get("sha256")

    def deleted_since_apply(self, path):
        """True when this owner wrote path before and it is gone now (the
        user deleted it). edit_text and merge_json then leave it deleted, on
        every apply until remove; write_owned does on hook runs (a manual
        apply writes an owned file again)."""
        path = os.path.abspath(path)
        return (self._record(path) is not None and path not in self.ops
                and not os.path.lexists(path))

    def _keep_deleted(self, path, what):
        """Plan nothing for a recorded file the user deleted: the record
        stays (remove still knows it), the file stays deleted. One whose
        folder is away (moved, a drive not mounted) is said so."""
        self.kept_absent.add(path)
        if self.app._folder_gone(path):
            self.warn_once("away:" + path,
                           "%s is not there (its folder is away: moved, or a drive not "
                           "mounted); not written, its record kept until the folder is back"
                           % self.env.tilde(path))
            return path
        self.warn_once("deleted:" + path,
                       "%s was deleted since apply; left deleted (%s)"
                       % (self.env.tilde(path), what))
        return path

    def _add(self, path, op):
        if path not in self.ops:
            self.order.append(path)
        self.ops[path] = op
        return path

    def drop(self, path):
        """Unplan a write of this run (a build that cannot be used without a
        later one that failed): a file recorded from an earlier apply is then
        removed like any file the owner no longer plans."""
        path = os.path.abspath(path)
        if self.ops.pop(path, None) is not None:
            self.order.remove(path)

    # writes (planned; the core commits them)
    def write_owned(self, path, text, meta=None, mode=None):
        """A file appglass creates and owns: deleted on remove. An adopted
        file (``appglass adopt``) is owned too, and restored from its backup
        on remove. mode: permission bits to set (0o755 for a script).

        Raises Conflict when the path exists and is not appglass's.
        """
        path = os.path.abspath(path)
        self._check_other_owner(path)
        rec = self._record(path)
        if rec is None and os.path.lexists(path):
            raise Conflict("%s exists and is not appglass's (left untouched)" % path)
        if rec is not None and rec["kind"] != "created" and not rec.get("adopted"):
            raise Conflict("%s is a user file, not an appglass file" % path)
        if self.deleted_since_apply(path) and self.app._folder_gone(path):
            # its folder is away (moved for a while): not made again
            return self._keep_deleted(path, None)
        if self.app.from_hook and self.deleted_since_apply(path):
            # the user deleted a file appglass owns: the theme hook must not
            # bring it back; a manual apply does
            return self._keep_deleted(path, "appglass apply writes it again")
        data = text.encode("utf-8") if isinstance(text, str) else bytes(text)
        return self._add(path, Op("owned", data, meta=meta, mode=mode))

    def keep_adopted(self, path):
        """An adopted file kept as it is (owned, same bytes and mode): a hand
        piece that cannot be retired yet. Returns the path, or None when it is
        not adopted or no longer there."""
        path = os.path.abspath(path)
        rec = self._record(path)
        if rec is None or not rec.get("adopted") or not os.path.isfile(path) \
                or os.path.islink(path):
            return None
        return self.write_owned(path, _read(path), mode=_mode(path))

    def retire(self, path):
        """A hand file whose job appglass took over: once adopted, it is
        deleted on apply (its backup kept) and restored by remove. A file
        that is not adopted is left alone (status reports it). Returns the
        path when retired, else None."""
        path = os.path.abspath(path)
        rec = self._record(path)
        if rec is None or not rec.get("adopted"):
            return None
        return self._add(path, Op("retire", b""))

    # launcher overrides and artifacts
    def system_desktop(self, desktop_id):
        """Path of the system launcher desktop_id (XDG_DATA_DIRS and flatpak
        exports, $XDG_DATA_HOME left out), or None."""
        from . import detect
        for d in detect.data_dirs(self.env):
            if d == os.path.abspath(self.env.data_home):
                continue
            p = os.path.join(d, "applications", desktop_id)
            if os.path.isfile(p):
                return p
        return None

    def desktop_override(self, desktop_id, fn):
        """$XDG_DATA_HOME/applications/<desktop_id>, owned, generated as
        fn(system text) on every apply (so it follows package updates; the
        record keeps the source path and its sha256). Removed on remove.

        Returns the path, or None without a system launcher. Raises Conflict
        for a launcher the user made (``appglass adopt`` hands it over) and
        for a symlink.
        """
        dest = os.path.abspath(os.path.join(self.env.data_home, "applications", desktop_id))
        src = self.system_desktop(desktop_id)
        if src is None:
            return None
        if os.path.islink(dest):
            raise Conflict("%s is a symlink; left untouched" % self.env.tilde(dest))
        rec = self._record(dest)
        if rec is None and os.path.lexists(dest) and self.app.state.owner_of(dest) is None:
            raise Conflict("%s is a hand-made launcher (%s)"
                           % (self.env.tilde(dest), hand_remedy(self.app, dest)))
        raw = _read(src)
        text = fn(raw.decode("utf-8", "replace"))
        return self.write_owned(dest, text, meta={"source": src, "source_sha256": sha(raw)})

    @property
    def cache_dir(self):
        """$XDG_CACHE_HOME/appglass/<owner>: where artifacts go."""
        return self.env.cache_path("appglass", self.owner)

    def artifact(self, name, build, stamp, dest=None, mode=None):
        """An owned file in cache_dir (or at the absolute path dest) built by
        build() -> bytes. build runs only when the recorded stamp differs
        from stamp or the file changed (a built shim survives applies without
        a rebuild). Removed on remove. A dry run never builds: the file is
        reported as one it would write."""
        path = os.path.abspath(dest or os.path.join(self.cache_dir, name))
        rec = self._record(path)
        cur = _read(path)
        if (rec is not None and rec.get("meta", {}).get("stamp") == stamp
                and cur is not None and sha(cur) == rec.get("sha256")):
            data = cur
        elif self.app.dry_run:
            self._check_other_owner(path)
            if rec is None and os.path.lexists(path):
                raise Conflict("%s exists and is not appglass's (left untouched)" % path)
            self.warn("%s: would build %s" % (name, self.env.tilde(path)))
            data = BUILD_PENDING
        else:
            data = build()
        return self.write_owned(path, data, meta={"artifact": True, "stamp": stamp}, mode=mode)

    def edit_text(self, path, fn, undo=None):
        """Edit a user text file: fn(text) -> new text ('' when absent).

        The original bytes are backed up and restored byte-identical on
        remove. fn must be idempotent. On re-apply fn gets the original
        text again (so the result is identical), unless the user changed the
        file since, then fn gets the current text. undo(text) -> text is used
        on remove only when the file changed since apply.
        """
        path = os.path.abspath(path)
        self._check_other_owner(path)
        rec = self._record(path)
        if rec is not None and rec["kind"] == "created" and rec.get("how") != "edit":
            raise Conflict("%s is an appglass-owned file, not a user file" % path)
        if self.deleted_since_apply(path):
            # appglass wrote it and the user deleted it: an opt-out
            return self._keep_deleted(path, "remove + apply writes it again")
        cur = _read_planned(path) if path not in self.ops else self.ops[path].data
        base = cur
        if rec is not None and path not in self.ops:
            if (cur is not None and sha(cur) == rec["sha256"]
                    and not rec.get("app_rewrote")) or rec.get("cut"):
                # unchanged since our last write (or cut half way by a
                # kill): rebuild from the original (after a user change,
                # the current text is the base for good)
                if rec["kind"] == "modified":
                    base = self.app.backup_bytes(rec)
                else:
                    base = None   # we created it: rebuild from empty
        if base is not None and os.path.lexists(path) and not os.path.isfile(path):
            raise Conflict("%s is not a regular file" % path)
        try:
            text = "" if base is None else base.decode("utf-8")
        except UnicodeDecodeError:
            raise Conflict("%s is not UTF-8 text" % path)
        new = fn(text)
        if not isinstance(new, str):
            raise AppglassError("edit fn for %s did not return text" % path)
        return self._add(path, Op("edit", new.encode("utf-8"), undo=undo))

    def merge_json(self, path, values, originals=None):
        """Merge top-level keys into a JSON object file (other keys kept).

        Written in place (same inode). On remove the original bytes come
        back, or, if the app rewrote the file since, only our keys are put
        back to their original values. originals ({key: value}) replaces the
        recorded original of those keys: what remove puts back.
        """
        path = os.path.abspath(path)
        self._check_other_owner(path)
        rec = self._record(path)
        if path not in self.ops and os.path.lexists(path) and not os.path.isfile(path):
            raise Conflict("%s is not a regular file (left untouched)" % path)
        if self.deleted_since_apply(path):
            return self._keep_deleted(path, "remove + apply writes it again")
        cur = _read_planned(path) if path not in self.ops else self.ops[path].data
        if rec is not None and rec.get("cut") and path not in self.ops:
            # cut half way by a kill: merged again from the original
            cur = self.app.backup_bytes(rec) if rec["kind"] == "modified" else None
        if cur is None or not cur.strip():
            obj = {}
        else:
            try:
                obj = json.loads(cur.decode("utf-8"))
            except ValueError:
                raise Conflict("%s is not valid JSON (left untouched)" % path)
            if not isinstance(obj, dict):
                raise Conflict("%s is not a JSON object (left untouched)" % path)
        keys = dict(rec.get("keys", {})) if rec else {}
        if path in self.ops and self.ops[path].keys:
            keys = dict(self.ops[path].keys)
        if path not in self.ops and self.changed_since_apply(path):
            # keys appglass set that the user (or the app) took out since:
            # an opt-out, so they stay out (the record keeps them for remove)
            out = sorted(k for k in values if "set" in keys.get(k, {}) and k not in obj)
            if out:
                self.warn_once("keys-out:" + path,
                               "%s no longer has %s since apply; kept without (remove + "
                               "apply puts them back)" % (self.env.tilde(path), ", ".join(out)))
                values = {k: v for k, v in values.items() if k not in out}
        for k, v in (originals or {}).items():
            keys[k] = dict(keys.get(k, {}), present=True, value=v)
        for k, v in values.items():
            if k not in keys:
                keys[k] = {"present": k in obj, "value": obj.get(k)}
            # "set": the value we wrote; remove leaves a key the app changed
            keys[k] = dict(keys[k], set=v)
            obj[k] = v
        data = (json.dumps(obj, indent=2) + "\n").encode("utf-8")
        if cur is not None and cur.strip():
            try:
                if json.loads(cur.decode("utf-8")) == obj:
                    data = cur      # nothing to change: keep the bytes
            except ValueError:
                pass
        return self._add(path, Op("json", data, keys=keys))


# ---------------------------------------------------------------- families

def discover(warn=None):
    """Import every appglass/families/<name>.py; a broken module is skipped."""
    from . import families as pkg
    warn = warn or (lambda m: None)
    out = {}
    for m in sorted(pkgutil.iter_modules(pkg.__path__), key=lambda m: m.name):
        if m.name.startswith("_"):
            continue
        try:
            mod = importlib.import_module("%s.%s" % (pkg.__name__, m.name))
        except Exception as ex:
            warn("family module %s failed to load: %s: %s" % (m.name, type(ex).__name__, ex))
            continue
        missing = [a for a in ("NAME", "APP_IDS", "installed", "apply") if not hasattr(mod, a)]
        if missing:
            warn("family module %s skipped: lacks %s" % (m.name, ", ".join(missing)))
            continue
        if mod.NAME in out or mod.NAME in CORE_OWNERS:
            warn("family module %s skipped: duplicate name %s" % (m.name, mod.NAME))
            continue
        out[mod.NAME] = mod
    return out


# ---------------------------------------------------------------- app

class App:
    def __init__(self, environ=None, out=None, err=None, quiet=False, lenient=False):
        self.env = Env(environ)
        self.out = out or sys.stdout
        self.err = err or sys.stderr
        self.quiet = quiet
        self.from_hook = False      # apply --from-hook (the matugen post_hook)
        self.typed = False          # appglass apply typed by the user (not an event)
        # an event run (the plugin's sync, the hook, the path units, doctor,
        # status: main sets it for every run that is not a command the user
        # typed): it never reverts, removes or forgets a file (no_event)
        self.event = False
        self.switched_off = set()   # the families the user's sync switched off
        self.dry_run = False
        self.changed = []           # every path written, deleted or restored this run
        from . import settings as _settings
        self.settings, self.settings_error = _settings.load(self.env)
        if self.settings_error:
            self.warn("settings ignored (defaults used): %s" % self.settings_error)
        self.palette = Palette(self.env, warn=self.warn)
        self.levels = Levels.from_env(self.env, self.settings)
        self.state_missing = not os.path.lexists(os.path.join(self.env.state_dir, "state.json"))
        self.state = State(self.env, lenient=lenient)
        self.state_unreadable = self.state.unreadable
        # no readable state.json, but the ring or backup/ holds something:
        # this run never takes the state dir out (the ring is the way back)
        self.lost_state = self.state_unreadable or (self.state_missing
                                                    and _rescue_left(self.env))
        # backup/ as this run found it (later in the run it holds this run's own)
        try:
            self.backups_at_start = (sorted(os.listdir(os.path.join(self.env.state_dir, "backup")))
                                     if self.state_missing else [])
        except OSError:
            self.backups_at_start = []
        # state.json as this run found it (unreadable too): the ring entry keeps it
        self._state_bytes = None if self.state_missing else _read(self.state.path)
        self.ring_entry = None      # this run's ring entry (made at its first write)
        self.ring_keep = None       # an entry pruning must keep (restore's source)
        self._ring_files = {}
        self._ring_seq = None
        self.keep_state_dir = False
        self.full_remove = False    # appglass remove (every owner, the hook too)
        self.forget_away = False    # appglass remove --forget-away
        self._orphans = None
        self.errors = 0
        self.families = discover(warn=self.warn)
        if self.state_missing:
            # sticky: while appglass files or originals are on disk without
            # their record, no command saves a fresh state.json over them
            self.state.save_guard = self.refuse_lost
        self.state.event_guard = self.no_event

    def no_event(self, what):
        """Raise in an event run: what reverts, removes or forgets a file
        (or the state dir) is the user's to ask for."""
        if self.event:
            raise EventRemove("an event run cannot %s (only a command typed by the user, "
                              "or the user's own switch, does); nothing taken out" % what)

    @contextlib.contextmanager
    def user_action(self):
        """The user's own switch inside an event run (glass off, a family
        switched off in the plugin): what it takes out is theirs to ask for."""
        ev = self.event
        self.event = False
        try:
            yield
        finally:
            self.event = ev

    def refuse_lost(self):
        why = lost_state_text(self)
        if why:
            raise LostState("%s. Nothing written. %s" % (why, RESCUE_HINT))

    # output
    def info(self, msg):
        if not self.quiet:
            print(msg, file=self.out)

    def warn(self, msg):
        print("appglass: warning: %s" % msg, file=self.err)

    def error(self, msg):
        self.errors += 1
        print("appglass: error: %s" % msg, file=self.err)

    def installed(self, fam):
        if fam.NAME in self.env.assume_not_installed:
            return False
        if fam.NAME in self.env.assume_installed:
            return True
        try:
            if fam.installed(self.env):
                return True
            # a generic family: installed when the engine routes an app to it
            # (a plain one too: its launchers are still ours, S7; one you
            # switched off too: its launcher goes back to the plain app; one
            # updated since its check: its launcher and record wait for it)
            ctx = self.ctx(fam.NAME)
            return bool(getattr(fam, "GENERIC", False)
                        and (ctx.records(generic_only=True)
                             or ctx.records(generic_only=True, plain=True)
                             or ctx.switched_off() or ctx.stale()))
        except Exception as ex:  # detection must never break apply
            self.warn("%s: install check failed: %s" % (fam.NAME, ex))
            return False

    def ctx(self, owner):
        return Ctx(self, owner)

    def backup_dir(self):
        return os.path.join(self.env.state_dir, "backup")

    def backup_bytes(self, rec):
        p = os.path.join(self.env.state_dir, rec["backup"])
        b = _read(p)
        if b is None:
            raise AppglassError("backup %s is missing" % p)
        if rec.get("orig_sha256") and sha(b) != rec["orig_sha256"]:
            # damaged on the disk or by hand: never put back as the original
            raise AppglassError("backup %s does not match the original recorded for it "
                                "(sha256): nothing restored from it (appglass restore "
                                "--list shows the ring)" % self.env.tilde(p))
        return b

    def backup(self, p, cur, before_write=None):
        """Save cur (p's bytes) in the state backup dir: {"backup", "orig_sha256"}.
        before_write(that) runs once the checks passed, before the copy is
        written (commit records the file first)."""
        env, st = self.env, self.state
        bname = hashlib.sha1(p.encode()).hexdigest()[:16] + ".orig"
        bpath = os.path.join(self.backup_dir(), bname)
        env.guard(bpath)
        if st.save_guard is not None:
            st.save_guard()
        old = _read(bpath) if os.path.isfile(bpath) else None
        if old is not None and old != cur and bname in st.unnamed_backups():
            # the original of an earlier state, its record gone: never lost
            hint = RESCUE_HINT
            if not self.state_missing:
                # a rescue or restore left it (the file was not recorded):
                # a cp hint only for a copy the ring vouches for
                why = _distrust(env, st, bname, p, old)
                if why is not None:
                    raise LostState("%s; nothing written (appglass restore --list shows the ring)"
                                    % untrusted_text(env, bpath, p, why))
                hint = ("%s first (then apply backs it up again); appglass restore --list "
                        "shows the ring" % cp_hint(env, bpath, p))
            raise LostState("%s holds an original of %s that state.json does not name; "
                            "nothing written. %s" % (env.tilde(bpath), env.tilde(p), hint))
        if not os.path.isdir(self.backup_dir()):
            st.save()  # creates the state dir (records created parents)
            os.makedirs(self.backup_dir(), exist_ok=True)
        out = {"backup": os.path.join("backup", bname), "orig_sha256": sha(cur)}
        if before_write is not None:
            before_write(out)
        if old != cur:
            self.snapshot(bpath)    # a restore of this run's entry takes it out again
            _write_durable(bpath, cur)
        u = st.data.get("untrusted")
        if old is None and isinstance(u, dict) and u.pop(bname, None) is not None and not u:
            del st.data["untrusted"]    # a new copy where an untrusted one was set aside
        return dict(out)

    # ---- the backup ring
    def snapshot(self, p):
        """Before this run first writes, deletes or restores p: p's bytes
        and mode (or that it was absent) go into this run's ring entry,
        with state.json as the run found it. The ring keeps RING_KEEP
        entries; appglass restore puts one back."""
        p = os.path.abspath(p)
        if self.dry_run or self.state.dry or p in self._ring_files:
            return
        entry = self._ring_entry()
        rec = {"link": os.readlink(p)} if os.path.islink(p) else {}
        if os.path.isfile(p):
            # a link to a file (dotfiles): the bytes behind it too, the
            # edits and merges write through it
            data = _read(p)
            blob = hashlib.sha1(p.encode()).hexdigest()[:16]
            bpath = os.path.join(entry, blob)
            self.env.guard(bpath)
            _write_durable(bpath, data)
            rec.update({"sha256": sha(data), "blob": blob, "mode": _mode(p)})
        elif rec:
            pass                # a link to no file: the link alone
        elif os.path.lexists(p):
            return              # not a file: appglass writes none there
        else:
            rec = {"absent": True}
            dirs = _missing_dirs(os.path.dirname(p))
            if dirs:
                rec["dirs"] = dirs      # restore takes them out again (when empty)
        self._ring_files[p] = rec
        self._write_manifest()

    def _write_manifest(self):
        doc = {"created": time.strftime("%Y-%m-%dT%H:%M:%S"), "files": self._ring_files,
               "state": self._state_bytes is not None, "seq": self._ring_seq}
        _atomic_write(os.path.join(self.ring_entry, "manifest.json"),
                      (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode())

    def _ring_entry(self):
        if self.ring_entry is not None:
            return self.ring_entry
        env = self.env
        root = ring_dir(env)
        t = time.time()
        # UTC: the names sort by time across a DST change or a new timezone
        name = time.strftime("%Y%m%d-%H%M%S", time.gmtime(t)) + "-%06d" % int((t % 1) * 1e6)
        base, n = name, 1
        while os.path.lexists(os.path.join(root, name)):
            name = "%s-%d" % (base, n)
            n += 1
        entry = os.path.join(root, name)
        # the ring's order: one more than its highest (the clock may stand
        # still or go back; names that collide get -1, -2 .. -10, which do
        # not sort)
        self._ring_seq = max([_ring_seq(env, x) for x in ring_entries(env)] + [0]) + 1
        for d in _missing_dirs(entry):
            env.guard(d)
        os.makedirs(entry)
        if self._state_bytes is not None:
            _atomic_write(os.path.join(entry, "state.json"), self._state_bytes)
        self.ring_entry = entry
        self._write_manifest()
        for x in os.listdir(root):
            # a dir with no manifest (a run killed before it wrote one) is
            # no entry: restore cannot use it
            xp = os.path.join(root, x)
            if x != name and RING_NAME.match(x) and os.path.isdir(xp) and not os.path.islink(xp) \
                    and not os.path.isfile(os.path.join(xp, "manifest.json")):
                env.guard(xp)
                shutil.rmtree(xp)
        names = ring_entries(env)
        # never the newest entry holding a state.json: with the state lost
        # (the entries since have none), the last one restore can give back
        last = next((x for x in reversed(names) if x != name
                     and os.path.isfile(os.path.join(root, x, "state.json"))), None)
        drop = [x for x in names if x not in (name, self.ring_keep, last)]
        while len(names) > RING_KEEP and drop:
            x = drop.pop(0)
            env.guard(os.path.join(root, x))
            shutil.rmtree(os.path.join(root, x))
            names.remove(x)
        return entry

    # ---- commit
    def commit(self, ctx, app_ids=None, dry_run=False):
        """Write a ctx's plan; revert files this owner had but no longer plans."""
        env, st = self.env, self.state
        owner = st.owners.get(ctx.owner, {"files": {}, "dirs": []})
        stale = [p for p in owner.get("files", {})
                 if p not in ctx.ops and p not in ctx.kept_absent]
        # guard everything before the first byte is written
        for p in list(ctx.ops) + stale:
            env.guard(p)
            for d in _missing_dirs(os.path.dirname(p)):
                env.guard(d)
        env.guard(st.path)
        changed = []
        if dry_run:
            for p in ctx.order:
                op = ctx.ops[p]
                if self._link_of_yours(owner["files"].get(p), p):
                    continue
                cur = _read(p)
                if op.kind == "retire":
                    if os.path.lexists(p):
                        changed.append(p)
                elif cur != op.data or (op.mode is not None and _mode(p) != op.mode):
                    changed.append(p)
            return changed
        if st.save_guard is not None:
            st.save_guard()     # before the first byte, not at the first save
        if not os.path.lexists(st.path):
            # state.json before the ring's first entry: a kill after that
            # entry is no lost state (nothing of the user's is written yet)
            st.save()
        if not self.event:
            # a file the owner no longer writes goes back, on a command the
            # user typed only
            self._revert_stale(ctx.owner, owner, stale)
        else:
            # an event (the hook, the plugin's sync): a target that vanished
            # (a vault on a drive not mounted) or is no longer planned keeps
            # its record, the disk is not touched; a later remove (or an
            # apply the user types) gives it back
            for p in stale:
                owner["files"][p]["unplanned"] = True
        for p in ctx.kept_absent:
            rec = owner["files"].get(p)
            if rec is not None and rec.get("how") in ("edit", "json") \
                    and not self._folder_gone(p):
                # sticky: if the file comes back, it is the user's
                rec["app_rewrote"] = True
        st.owners[ctx.owner] = owner
        if ctx.once:
            owner["warned"] = sorted(ctx.once)
        else:
            owner.pop("warned", None)
        if app_ids is not None:
            owner["app_ids"] = list(app_ids)
        for p in ctx.order:
            op = ctx.ops[p]
            rec = owner["files"].get(p)
            # recorded before it is written: a kill between the two leaves
            # a record State.settle reads against the disk
            prev = json.loads(json.dumps(rec)) if rec is not None else None
            if op.kind == "retire":
                # adopted and taken over: deleted, the backup kept for remove
                cur = _read(p) if os.path.isfile(p) else None
                if rec is not None:
                    rec["retired"] = True
                    rec["sha256"] = None
                    rec["pending"] = {"old": sha(cur) if cur is not None else None,
                                      "new": None, "prev": prev}
                    owner["files"][p] = rec
                    st.save()
                try:
                    if self._retire_file(p, rec):
                        changed.append(p)
                except Exception:
                    if rec is not None:
                        self._unpend(ctx.owner, p, rec, prev, False)
                    raise
                rec.pop("pending", None)
                owner["files"][p] = rec
                st.save()
                continue
            if self._link_of_yours(rec, p):
                # a file appglass created, a link of yours now (to a dotfiles
                # folder): yours, not written through nor replaced
                self.warn("%s is a link now (appglass created a file there); left as is"
                          % self.env.tilde(p))
                continue
            if rec is not None:
                rec.pop("retired", None)
                rec.pop("unplanned", None)
            cur = _read(p)
            if cur != op.data or (op.mode is not None and _mode(p) != op.mode):
                self.snapshot(p)
            new_dirs = _missing_dirs(os.path.dirname(p))
            if new_dirs:
                # recorded before they are made (a kill between: remove
                # skips one that is not there)
                owner.setdefault("dirs", []).extend(new_dirs)
                st.save()
            for i, d in enumerate(new_dirs):
                try:
                    os.mkdir(d)
                except OSError:
                    # not made (not ours, nor the ones under it): out of
                    # the record before the error goes on
                    for x in new_dirs[i:]:
                        owner["dirs"].remove(x)
                    st.save()
                    raise
            backed = False
            if rec is None:
                if cur is None:
                    rec = {"kind": "created", "how": "owned" if op.kind == "owned" else op.kind}
                else:
                    if op.kind == "owned":
                        raise Conflict("%s appeared during apply" % p)
                    had = os.path.isfile(os.path.join(self.backup_dir(), _bname(p)))

                    def pend(info, p=p, op=op, cur=cur):
                        # recorded before its original is copied: a kill
                        # leaves no original that no record names
                        if cur != op.data:
                            owner["files"][p] = dict(
                                info, kind="modified", how=op.kind, sha256=sha(op.data),
                                pending={"old": sha(cur), "new": sha(op.data), "prev": None})
                            st.save()
                    rec = dict(self.backup(p, cur, before_write=pend), kind="modified",
                               how=op.kind)
                    backed = not had
            elif (rec.get("how") == "owned" and cur is not None and cur != op.data
                  and sha(cur) != rec.get("sha256") and not rec.get("cut")
                  and not (rec.get("meta") or {}).get("artifact")
                  and ctx.owner != "settings" and not _saved_aside(p, cur)):
                # a file appglass owns whole, edited by hand since: written
                # again, the hand version saved beside it first (doctor --fix
                # saved it already: not twice). settings.json is no render:
                # appglass set writes it from the hand version, edit kept
                keep = _aside_name(self.env, p)
                _write_durable(keep, cur)
                self.warn("%s changed by hand since apply; written again, your version "
                          "saved as %s" % (self.env.tilde(p), self.env.tilde(keep)))
            elif (rec.get("how") in ("json", "edit") and cur is not None
                  and sha(cur) != rec.get("sha256") and not rec.get("cut")):
                # the app or the user rewrote the file since the last apply:
                # the backup no longer holds their changes, so remove must
                # strip only ours (json keys / the owner's undo; sticky)
                rec["app_rewrote"] = True
            if op.keys is not None:
                rec["keys"] = op.keys
            if op.meta:
                rec["meta"] = op.meta
            else:
                rec.pop("meta", None)
            if (rec["kind"] == "created" and rec.get("how") == "edit"
                    and not rec.get("app_rewrote")):
                # built from empty: what the owner's undo leaves of it is not
                # the user's, so a remove that ends there deletes the file
                pristine = self._pristine(ctx.owner, p, op)
                if pristine is None:
                    rec.pop("pristine_sha256", None)
                else:
                    rec["pristine_sha256"] = pristine
            if cur != op.data:
                rec["sha256"] = sha(op.data)
                rec["pending"] = {"old": sha(cur) if cur is not None else None,
                                  "new": rec["sha256"], "prev": prev}
                owner["files"][p] = rec
                st.save()
                try:
                    if op.kind == "owned":
                        _atomic_write(p, op.data)
                    else:
                        _inplace_write(p, op.data)
                except Exception:
                    # not written (a read-only file): the record as before,
                    # and no original left that no record names
                    self._unpend(ctx.owner, p, rec, prev, backed)
                    raise
                rec.pop("pending", None)
                changed.append(p)
            rec.pop("cut", None)     # (its new bytes whole on the disk now)
            if op.mode is not None and _mode(p) != op.mode:
                os.chmod(p, op.mode)
                if p not in changed:
                    changed.append(p)
            rec["sha256"] = sha(op.data)
            owner["files"][p] = rec
            st.save()
        st.save()
        for p in changed:
            self._note(p)
        return changed

    @staticmethod
    def _link_of_yours(rec, p):
        """p, a file appglass created, is a link now: the user's."""
        return rec is not None and rec.get("kind") == "created" and os.path.islink(p)

    def _unpend(self, name, p, rec, prev, backed):
        """A write of p that failed (a read-only file): when p still holds
        its old bytes, the record goes back to what it was (none, for a
        record this run made), and an original this run backed up goes
        with it, so no original is left that no record names."""
        st = self.state
        files = st.owners[name]["files"]
        pend = rec.pop("pending", None) or {}
        try:
            now = sha(_read(p)) if os.path.isfile(p) else (
                "" if os.path.lexists(p) else None)
        except OSError:
            now = ""
        if now == pend.get("old"):
            if prev is not None:
                files[p] = prev
            else:
                files.pop(p, None)
                st.saved.pop((name, p), None)    # made by this run: not forgotten
                b = os.path.join(self.env.state_dir, rec.get("backup") or "")
                if backed and rec.get("backup") and os.path.isfile(b) \
                        and now is not None and sha(_read(b)) == now:
                    os.remove(b)
                    try:
                        os.rmdir(self.backup_dir())
                    except OSError:
                        pass
        st.save()

    def _revert_stale(self, owner_name, owner, stale):
        """The files owner no longer plans go back (a command the user typed,
        or the user's own switch); one whose folder is gone (a vault on a
        drive not mounted) keeps its record until the folder is back."""
        self.no_event("revert the files %s no longer writes" % owner_name)
        away = self._keep_away(owner_name, [p for p in stale if self._folder_gone(p)])
        for p in stale:
            if p in away:
                continue
            self._revert(owner_name, p, owner["files"][p])
            self._drop_backup(owner["files"].pop(p))
            self._note(p)

    def _retire_file(self, p, rec):
        """Delete p, a hand file appglass adopted and took over (its original
        stays in backup/ for remove). True when it was there."""
        if rec is None or not rec.get("adopted") or not rec.get("backup"):
            raise AppglassError("%s is not an adopted file with its original backed up; "
                                "not deleted" % p)
        if not os.path.lexists(p):
            return False
        self.snapshot(p)
        os.remove(p)
        return True

    def _folder_gone(self, p):
        """p's folder, or one above it that appglass did not make, is not
        there: a vault on a drive not mounted, a folder moved away. Its
        record stays; the file is not the user's deleted one."""
        made = {d for o in self.state.owners.values() for d in o.get("dirs", [])}
        d = os.path.dirname(os.path.abspath(p))
        while not os.path.isdir(d):
            if d not in made:
                return True
            up = os.path.dirname(d)
            if up == d:
                return True
            d = up
        return False

    def _keep_away(self, owner_name, paths):
        """Keep the records of paths whose folder is gone (marked absent),
        and say so. Returns the set of paths."""
        owner = self.state.owners.get(owner_name, {})
        for p in paths:
            owner["files"][p]["unplanned"] = True
            owner["files"][p]["absent"] = True
        for p in paths:
            self.warn("%s: %s is not there (its folder is gone: a drive not mounted, or "
                      "moved); its record is kept, appglass remove gives it back once the "
                      "folder is back (appglass remove --forget-away forgets it, if it is "
                      "gone for good)" % (owner_name, self.env.tilde(p)))
        return set(paths)

    def _forget_away(self, owner_name, paths):
        """remove --forget-away: drop the records of paths whose folder is
        gone; nothing is written there now. An original in backup/ is the
        only copy left of the user's file (the folder may come back): it
        stays, named in "originals", and the state folder with it, as for
        an original a rescue could not record (State.destroy)."""
        self.no_event("forget the records of %s" % owner_name)
        env, owner = self.env, self.state.owners[owner_name]
        for p in paths:
            rec = owner["files"].pop(p)
            b = rec.get("backup")
            bp = os.path.join(env.state_dir, b) if b else None
            if bp and os.path.isfile(bp):
                origs = self.state.data.setdefault("originals", {})
                origs[os.path.basename(b)] = p
                self.state.save()
                self.warn("%s: forgot %s (its folder is gone; nothing is written there "
                          "now). Its original is kept in %s, and the state folder with "
                          "it (a full remove too), until that file holds it again or you "
                          "delete the copy: %s"
                          % (owner_name, env.tilde(p), env.tilde(bp), cp_hint(env, bp, p)))
                continue
            self._drop_backup(rec)
            self.state.save()
            made = sorted(d for d in owner.get("dirs", []) if p.startswith(d + os.sep))
            self.warn("%s: forgot %s (its folder is gone; nothing is written there now)%s"
                      % (owner_name, env.tilde(p),
                         ". appglass made it%s: if the folder comes back, delete %s by hand"
                         % ((" and the folder %s" % ", ".join(env.tilde(d) for d in made),
                             "them") if made else ("", "it"))
                         if rec.get("kind") == "created" else ""))

    def _note(self, p):
        if p not in self.changed:
            self.changed.append(p)

    def _revert(self, owner_name, p, rec):
        self.no_event("revert %s" % p)
        env = self.env
        env.guard(p)
        self.snapshot(p)
        tmp = _tmp_name(p)
        if os.path.isfile(tmp) and not os.path.islink(tmp):
            os.remove(tmp)     # the new bytes of a write a kill cut before its replace
        if rec.get("kind") == "created" and os.path.islink(p):
            # appglass made a plain file there: the link is yours now
            self.warn("%s is a link now (appglass created a file there); left as is" % p)
            return
        if os.path.lexists(p) and not os.path.isfile(p):
            self.warn("%s is no longer a regular file; left as is" % p)
            return
        try:
            cur = _read(p)
        except OSError as ex:
            self.warn("%s cannot be read (%s); left as is"
                      % (p, ex.strerror or type(ex).__name__))
            return
        if (cur is not None and rec.get("backup") and rec.get("orig_sha256")
                and sha(cur) == rec["orig_sha256"]):
            # the original is back already (a remove cut after it put it
            # back, its backup dropped or not): nothing to read or write
            if rec.get("orig_mode") is not None and _mode(p) != rec["orig_mode"]:
                os.chmod(p, rec["orig_mode"])
            return
        if cur is not None and rec.get("cut"):
            # a write a kill cut half way (State.settle): no edit of the
            # user's, so no undo runs on it; the bytes are saved aside all
            # the same (a hand edit made after the kill is in them)
            if rec["kind"] == "created" and not cur:
                os.remove(p)     # an empty file: nothing in it to keep
                return
            keep = _aside_name(env, p)
            if rec["kind"] == "created":
                _write_durable(keep, cur)
                os.remove(p)
                self.warn("%s was cut half way by a stopped run; deleted, what the cut "
                          "left saved as %s" % (p, keep))
                return
            orig = self.backup_bytes(rec)
            _write_durable(keep, cur)
            self._put(owner_name, p, rec, orig)
            if rec.get("orig_mode") is not None and _mode(p) != rec["orig_mode"]:
                os.chmod(p, rec["orig_mode"])
            self.warn("%s was cut half way by a stopped run; original restored, what the "
                      "cut left saved as %s" % (p, keep))
            return
        if cur is None and rec.get("retired"):
            # a hand file appglass took over and deleted: given back
            orig = self.backup_bytes(rec)
            _atomic_write(p, orig)
            if rec.get("orig_mode") is not None:
                os.chmod(p, rec["orig_mode"])
            return
        if cur is None and rec["kind"] == "modified":
            # the user deleted a file appglass had edited: an opt-out, so the
            # backup is not put back (it is dropped with the record)
            self.warn("%s was deleted since apply; left deleted" % p)
            return
        diverged = cur is not None and (sha(cur) != rec.get("sha256")
                                        or bool(rec.get("app_rewrote")))
        if rec["kind"] == "created":
            if cur is None:
                return
            if diverged and owner_name == "settings":
                # the user edited the settings appglass created: theirs now
                self.warn("%s changed since appglass created it; kept as is" % p)
                return
            if rec.get("how") == "owned" or not diverged:
                if (diverged and rec.get("how") == "owned" and sha(cur) != rec.get("sha256")
                        and not rec.get("cut") and not (rec.get("meta") or {}).get("artifact")
                        and not _saved_aside(p, cur)):
                    # edited by hand since apply: the hand version saved
                    # beside it first, as apply does
                    keep = _aside_name(self.env, p)
                    _write_durable(keep, cur)
                    self.warn("%s changed by hand since apply; removed, your version "
                              "saved as %s" % (self.env.tilde(p), self.env.tilde(keep)))
                os.remove(p)
                return
            if rec.get("how") == "json":
                try:
                    obj = _unmerge_json(cur, rec.get("keys", {}))
                    if not obj:
                        os.remove(p)
                    elif obj != json.loads(cur.decode("utf-8")):
                        self._put(owner_name, p, rec, (json.dumps(obj, indent=2) + "\n").encode())
                    return    # (none of ours left in it: their bytes kept)
                except (ValueError, AttributeError):
                    pass
            # a file we created by editing, changed since by the user: take
            # our part out with the owner's undo; delete the file when nothing
            # of the user's is left
            undo = self._undo_for(owner_name, p)
            if undo is not None:
                try:
                    rest = undo(cur.decode("utf-8")).encode("utf-8")
                except Exception as ex:
                    self.warn("%s: undo failed (%s); kept as is" % (p, ex))
                    return
                if not rest.strip() or sha(rest.strip()) == rec.get("pristine_sha256"):
                    os.remove(p)
                    return
                self._put(owner_name, p, rec, rest)
                self.warn("%s changed since appglass created it; appglass parts "
                          "removed, your changes kept" % p)
                return
            self.warn("%s changed since appglass created it; kept as is" % p)
            return
        orig = self.backup_bytes(rec)
        if not diverged:
            self._put(owner_name, p, rec, orig)
            if rec.get("orig_mode") is not None and _mode(p) != rec["orig_mode"]:
                os.chmod(p, rec["orig_mode"])
            return
        if rec.get("how") == "json":
            try:
                obj = _unmerge_json(cur, rec.get("keys", {}))
                try:
                    same = json.loads(orig.decode("utf-8")) == obj
                except ValueError:
                    same = False
                # nothing of the app's left: the original bytes, else the
                # merge (none of ours left in it: their bytes kept)
                if same:
                    self._put(owner_name, p, rec, orig)
                elif obj != json.loads(cur.decode("utf-8")):
                    self._put(owner_name, p, rec, (json.dumps(obj, indent=2) + "\n").encode())
                return
            except (ValueError, AttributeError):
                pass
        # an adopted file is ours whole: no undo, the user's version is saved aside
        undo = None if rec.get("how") == "owned" else self._undo_for(owner_name, p)
        if undo is not None:
            try:
                self._put(owner_name, p, rec, undo(cur.decode("utf-8")).encode("utf-8"))
                self.warn("%s changed since apply; appglass parts removed, your changes kept" % p)
                return
            except Exception as ex:
                self.warn("%s: undo failed (%s); restoring the original" % (p, ex))
        keep = _aside_name(env, p)   # an earlier saved-aside version stays
        _write_durable(keep, cur)   # on the disk before the original goes over p
        self._put(owner_name, p, rec, orig)
        self.warn("%s changed since apply; original restored, your version saved as %s" % (p, keep))

    def _put(self, owner_name, p, rec, data):
        """An in-place write of remove (the original back, what an undo or
        an unmerge leaves): recorded as pending first, like commit's, so a
        kill inside it leaves a file State.settle marks cut."""
        st = self.state
        if (st.owners.get(owner_name) or {}).get("files", {}).get(p) is rec and not st.dry:
            cur = _read(p)
            prev = json.loads(json.dumps(rec))
            prev.pop("pending", None)
            rec["pending"] = {"old": sha(cur) if cur is not None else None,
                              "new": sha(data), "prev": prev, "revert": True}
            st.save()
        try:
            _inplace_write(p, data)
        finally:
            rec.pop("pending", None)

    def _pristine(self, owner_name, path, op):
        """sha256 of what the undo leaves of op.data, outer whitespace
        stripped (None without an undo)."""
        undo = op.undo or self._undo_for(owner_name, path)
        if undo is None:
            return None
        try:
            return sha(undo(op.data.decode("utf-8")).encode("utf-8").strip())
        except Exception:
            return None

    def _undo_for(self, owner_name, path):
        """Ask the owner for an undo fn (families/core expose undo(path) optionally)."""
        if owner_name == "niri":
            from . import niri
            return niri.undo_for(self, path)
        if owner_name == "hook":
            from . import hook
            return hook.undo_for(self, path)
        fam = self.families.get(owner_name)
        fn = getattr(fam, "undo", None) if fam else None
        if fn is None:
            return None
        return lambda text: fn(self.env, path, text)

    def _drop_backup(self, rec):
        """Delete rec's backup/*.orig once no record refers to it."""
        self.no_event("forget a backup")
        b = rec.get("backup")
        if not b:
            return
        for o in self.state.owners.values():
            for r in o.get("files", {}).values():
                if r is not rec and r.get("backup") == b:
                    return
        p = os.path.join(self.env.state_dir, b)
        self.env.guard(p)
        # the ring entry's state.json still names it: a restore finds it again
        self.snapshot(p)
        try:
            os.remove(p)
        except FileNotFoundError:
            pass
        try:
            os.rmdir(self.backup_dir())
        except OSError:
            pass

    def check_backups(self, names):
        """Before a remove takes anything out: every original it will put
        back (a file that does not hold it already) is in backup/ with the
        bytes recorded for it. One missing or damaged stops the remove
        before its first file, not half way."""
        bad = []
        for name in names:
            for p, rec in sorted(self.state.owners.get(name, {}).get("files", {}).items()):
                if not rec.get("backup") or rec.get("kind") == "created" \
                        or self._folder_gone(p):
                    continue
                try:
                    cur = _read(p) if os.path.isfile(p) else None
                except OSError:
                    cur = None
                if cur is not None and sha(cur) == rec.get("orig_sha256"):
                    continue
                if cur is None and not rec.get("retired"):
                    continue
                b = _read(os.path.join(self.env.state_dir, rec["backup"]))
                if b is None or (rec.get("orig_sha256") and sha(b) != rec["orig_sha256"]):
                    bad.append("%s (backup %s %s)" % (
                        self.env.tilde(p), self.env.tilde(os.path.join(
                            self.env.state_dir, rec["backup"])),
                        "is missing" if b is None else
                        "does not match the original recorded for it, sha256"))
        if bad:
            raise AppglassError("the original of %s: nothing removed (put the original "
                                "back in backup/ by hand, or appglass restore --list shows "
                                "the ring)" % "; of ".join(bad))

    def remove_owner(self, name):
        self.no_event("remove %s's files" % name)
        owner = self.state.owners.get(name)
        if not owner:
            return False
        for p in list(owner.get("files", {})):
            self.env.guard(p)
        gone = [p for p in owner.get("files", {}) if self._folder_gone(p)]
        if self.forget_away:
            self._forget_away(name, gone)
            gone = []
        away = self._keep_away(name, gone)
        for p, rec in list(owner.get("files", {}).items()):
            if p in away:
                continue
            self._revert(name, p, rec)
            self._drop_backup(owner["files"].pop(p))
            self.state.save()
            self._note(p)
        # the dirs it made in a folder that is away stay with the owner
        held = [d for d in owner.get("dirs", []) if any(p.startswith(d + os.sep) for p in away)]
        for d in sorted(set(owner.get("dirs", [])) - set(held), key=len, reverse=True):
            try:
                os.rmdir(d)
            except OSError:
                # another owner's file is in it (a dir both write into): the
                # dir goes with that owner's remove
                heir = next((o for n, o in self.state.owners.items() if n != name
                             and any(f.startswith(d + os.sep) for f in o.get("files", {}))),
                            None)
                if heir is not None and d not in heir.setdefault("dirs", []):
                    heir["dirs"].append(d)
        if away:
            # the owner stays with the records of the folders that are away
            owner["dirs"] = held
            self.state.save()
            return True
        del self.state.owners[name]
        self.state.save()
        # what a family keeps outside its owned files (the electron copies)
        drop = getattr(self.families.get(name), "drop_cache", None)
        if drop:
            drop(self.env)
        return True

    def finish(self):
        """Drop the state dir once nothing is owned any more."""
        if not self.state.owners:
            self.state.destroy()

    # ---- niri sync
    def sync_niri(self, dry_run=False, extra_ids=()):
        from . import niri
        return niri.sync(self, dry_run=dry_run, extra_ids=extra_ids)


# ---------------------------------------------------------------- commands

def _lock(env):
    d = env.state_dir
    problem = state_link_problem(env)
    if problem:
        raise AppglassError(problem)
    for p in _missing_dirs(d):
        env.guard(p)
    lock = os.path.join(d, ".lock")
    env.guard(lock)
    while True:
        created = _missing_dirs(d)
        os.makedirs(d, exist_ok=True)
        try:
            f = open(lock, "a")
        except FileNotFoundError:
            continue                    # the dir went before the open: make it again
        fcntl.flock(f, fcntl.LOCK_EX)
        # the run before took the dir (and this .lock) out while we waited:
        # a lock on that unlinked file shuts out no one, take the live one
        try:
            st = os.stat(lock)
            if (st.st_ino, st.st_dev) == (os.fstat(f.fileno()).st_ino,
                                          os.fstat(f.fileno()).st_dev):
                return f, created
        except FileNotFoundError:
            pass
        f.close()


def _rescue_left(env):
    """The ring or backup/ holds something: with state.json missing or
    unreadable that is the only way back (appglass restore)."""
    try:
        backup = os.listdir(os.path.join(env.state_dir, "backup"))
    except OSError:
        backup = []
    return bool(ring_entries(env) or backup)


def _unlock(env, lockf, created, app, failed=False):
    """Release the lock. A run that ended with nothing owned takes the state
    dir out; a run that failed, or started without a readable state.json
    while the ring or backup/ held something, touches nothing but its own
    lock (the ring is the way back). The lock goes last: what is saved or
    taken out here is done while no other run can start."""
    try:
        st = app.state if app is not None else None
        if st is None or failed or app.lost_state or (
                app.event and not (st.owners or st.data.get("parked") or app.keep_state_dir)):
            # (an event run takes no state dir out: only its own lock)
            # touch nothing but our own lock
            if created:
                try:
                    os.remove(os.path.join(env.state_dir, ".lock"))
                except OSError:
                    pass
                for p in sorted(created, key=len, reverse=True):
                    try:
                        os.rmdir(p)
                    except OSError:
                        pass
            return
        if st.owners or st.data.get("parked") or app.keep_state_dir:
            if created and not st.data.get("state_parents"):
                st.data["state_parents"] = created
                st.save()
            return
        # nothing owned: the dir holds the lock, the ring of this state (and a
        # stale colors.json). The ring goes with it only after a full remove or
        # a run that wrote (its own entry ends the ring's story); a run that
        # wrote nothing (an event, after a restore) leaves the ring as it is
        if not (st.owners or st.data.get("parked") or app.keep_state_dir) and not app.event and (
                app.full_remove or app.ring_entry is not None or not ring_entries(env)):
            kept = st.destroy(created)
            if kept:
                what = ". ".join(_kept_text(env, st, n) for n in kept)
                app.warn("%s kept with its ring: backup/ holds copies no record names. %s. "
                         "appglass restore --list shows the saved states"
                         % (env.tilde(env.state_dir), what))
            _warn_left_in_link(app, st)
    finally:
        try:
            lockf.close()
        except OSError:
            pass


def _warn_left_in_link(app, st):
    left = getattr(st, "left_in_link", None)
    if left:
        app.warn("%s is a link to %s: appglass's state is out of it; kept there, not "
                 "appglass's: %s" % (app.env.tilde(app.env.state_dir),
                                     app.env.tilde(os.path.realpath(app.env.state_dir)),
                                     ", ".join(left)))


def _selected(app, only):
    if not only:
        return sorted(app.families)
    names = _split(only)
    bad = [n for n in names if n not in app.families]
    if bad:
        raise AppglassError("unknown family: %s (known: %s)"
                            % (", ".join(bad), ", ".join(sorted(app.families))))
    return names


def _family_enabled(app, name):
    """A family is on unless settings switch it off. An OPT_IN family (an
    injected route) is on unless apps.<name>.enabled or every apps.<key>.enabled
    of its KEYS that is set is false; the engine's gate (engine.family_gate)
    then decides when it goes live."""
    from . import settings as _settings
    fam = app.families.get(name)
    if not getattr(fam, "OPT_IN", False):
        return _settings.app_enabled(app.settings, name, True)
    own = app.settings.get("apps", {}).get(name)
    if isinstance(own, dict) and "enabled" in own:
        if own["enabled"] is False and getattr(fam, "GENERIC", False):
            # a generic family off: still on for an app you switched on
            # (adapters.switch: the app's own switch wins)
            try:
                return bool(app.ctx(name).records())
            except Exception:
                return False
        return bool(own["enabled"])
    # the engine's gate in place of OPT_IN (engine.family_gate): on unless
    # every key is switched off; it goes live once checked
    keys = getattr(fam, "KEYS", ())
    vals = [app.settings.get("apps", {}).get(k) for k in keys]
    vals = [bool(v["enabled"]) for v in vals if isinstance(v, dict) and "enabled" in v]
    return not vals or any(vals)


def _user_removes(app, why, name):
    """Whether apply takes out the files of a family it skips for why. An
    event removes nothing (the matugen hook, the path units, the plugin's
    sync at load, reload or re-seed): never from the hook; in the plugin's
    sync only a family this very sync switched off (the user's switch); on
    a command typed, a family off in settings goes, and a family not
    detected goes only on an apply the user typed (detection can miss an
    app for a moment)."""
    if app.from_hook:
        return False
    if app.event:
        return why == "off in settings" and name in app.switched_off
    return why == "off in settings" or app.typed


def cmd_apply(app, only=None, dry_run=False, from_hook=False):
    app.from_hook = from_hook
    if from_hook:
        app.event = True
    app.dry_run = dry_run
    refuse_orphans(app)
    if app.settings_error and not from_hook:
        raise AppglassError("settings.json is invalid (%s); fix it with appglass set, "
                            "or delete it for the defaults" % app.settings_error)
    if app.settings_error:
        # a hook run on the defaults would drop the user's levels and bring
        # back a family switched off: the files stay as the last good run left them
        app.warn("settings.json is invalid (%s): nothing refreshed; fix it with "
                 "appglass set, or delete it for the defaults" % app.settings_error)
        return
    if not app.settings.get("enabled", True):
        app.info("glass is off in settings.json (enabled false): nothing applied "
                 "(appglass remove takes the files out)")
        return
    if from_hook:
        # the matugen post_hook: refresh only what the user applied (state.json),
        # never bring back a family that was never applied or was removed
        names = [n for n in app.state.families() if n in app.families]
        for n in app.state.families():
            if n not in app.families:
                app.warn("%s: recorded in state.json but its module is missing; "
                         "left as is" % n)
        if not names:
            app.info("nothing applied yet: nothing to refresh")
            return
        names = sorted(set(names) | set(_engine_new_families(app)))
    else:
        names = _selected(app, only)
        if not only and not dry_run:
            # a full apply: later hook runs bring in what the engine routes
            # new apps to (B5); after only `apply --only` they refresh just
            # what was applied
            app.state.data["auto"] = True
        if app.state.data.get("user_removed"):
            app.state.data["user_removed"] = [n for n in app.state.data["user_removed"]
                                              if n not in names]
    from . import engine
    if not dry_run:
        engine.drop_unjudged(app)
    planned = []
    for name in names:
        fam = app.families[name]
        why = None
        if not app.installed(fam):
            why = "not installed"
        elif not _family_enabled(app, name):
            why = "off in settings"
        gated = None if why else engine.family_gate(app, name)
        if gated:
            # waiting for a check, or stale after an update: the files stay
            # (no apply removes for this), the wrapper starts the plain app
            # (engine plain/ marker) and niri leaves its windows opaque
            st_, reason = gated
            app.info("%s: %s, skipped: %s" % (name, st_, reason) + (
                " (files kept, the app runs plain)" if name in app.state.owners else ""))
            continue
        if why:
            if name in app.state.owners and _user_removes(app, why, name):
                if dry_run:
                    app.info("%s: %s, would remove its files" % (name, why))
                else:
                    with app.user_action():
                        app.remove_owner(name)
                    app.info("%s: %s, files removed" % (name, why))
            elif name in app.state.owners:
                app.info("%s: %s, left as is (appglass apply --only %s or appglass "
                         "remove --only %s takes its files out)" % (name, why, name, name))
            else:
                app.info("%s: %s, skipped" % (name, why))
            continue
        ctx = app.ctx(name)
        try:
            try:
                fam.apply(ctx)
            finally:
                # the reasons a family gives before it skips are worth showing
                for m in ctx.messages:
                    app.warn("%s: %s" % (name, m))
            ids = list(fam.APP_IDS if ctx.app_ids is None else ctx.app_ids)
            changed = app.commit(ctx, app_ids=ids, dry_run=dry_run)
        except (SandboxViolation, LostState, EventRemove):
            raise
        except Conflict as ex:
            app.warn("%s: skipped: %s" % (name, ex))
            _note_needs(app, name, getattr(ex, "needs", None), dry_run)
            continue
        except Exception as ex:
            app.error("%s: %s: %s" % (name, type(ex).__name__, ex))
            continue
        _note_needs(app, name, None, dry_run)
        if dry_run:
            planned.extend(ids)
        gone = [p for p in changed if p in ctx.ops and ctx.ops[p].kind == "retire"]
        wrote = [p for p in changed if p not in gone]
        if wrote:
            app.info("%s: %s %s" % (name, "would write" if dry_run else "wrote",
                                    ", ".join(wrote)))
        if gone:
            app.info("%s: %s %s (retired, restored by remove)"
                     % (name, "would delete" if dry_run else "deleted", ", ".join(gone)))
        if not changed:
            app.info("%s: up to date" % name)
    _engine_pass(app, dry_run, None if from_hook or not only else names)
    app.sync_niri(dry_run=dry_run, extra_ids=planned)
    if not from_hook:
        warn_hand_files(app)


def _engine_new_families(app):
    """The hook run: families not applied yet that the engine now routes
    apps to (a generic family with a new record, an injected family checked
    PASS), unless the user removed it (remove --only) or switched it off."""
    from . import engine
    if not app.state.owners or not app.state.data.get("auto"):
        return []
    removed = set(app.state.data.get("user_removed") or ())
    out = []
    for name in sorted(app.families):
        fam = app.families[name]
        if name in app.state.owners or name in removed or not _family_enabled(app, name):
            continue
        if getattr(fam, "GENERIC", False):
            ctx = app.ctx(name)
            try:
                if ctx.records(generic_only=True) and app.installed(fam):
                    out.append(name)
            except Exception as ex:  # a detect bug must not stop the refresh
                app.warn("%s: engine: %s" % (name, ex))
        elif getattr(fam, "OPT_IN", False) and app.installed(fam) and \
                engine.family_gate(app, name) is None and any(
                    engine.store(app).get(k).get("verify") for k in engine.family_keys(app, name)):
            out.append(name)
    return out


def _engine_pass(app, dry_run, families=None):
    """Queue checks and set the plain markers the gate asks for; start the
    verify unit when the queue is not empty. families: what a typed
    apply --only applied (its checks only)."""
    from . import engine
    try:
        engine.refresh(app, dry=dry_run, families=families)
    except (SandboxViolation, LostState, EventRemove):
        raise
    except Exception as ex:
        app.warn("engine: %s: %s" % (type(ex).__name__, ex))
        return
    if not dry_run and engine.store(app).data["queue"]:
        from . import hook
        hook.start_verify(app)


def cmd_remove(app, only=None, keep_hook=False, forget_away=False):
    app.no_event("remove")
    app.forget_away = forget_away
    if app.lost_state:
        raise AppglassError("state.json is %s (%s) but the backup ring holds saved states: "
                            "nothing removed. %s"
                            % ("unreadable" if app.state_unreadable else "missing",
                               app.env.tilde(app.state.path), RESCUE_HINT))
    # no record and no ring, but marked files on disk: remove would delete
    # nothing of them and still drop the cache; it refuses like apply does
    refuse_orphans(app)
    if only:
        names = _selected(app, only)
        app.check_backups(names)
        parked = app.state.data.get("parked")
        if parked:
            # glass off parked these: removed, glass on must not adopt them again
            for p in [p for p, r in parked.items() if r.get("owner") in names]:
                del parked[p]
            if not parked:
                del app.state.data["parked"]
            app.state.save()
        removed_now = [n for n in names if n in app.state.owners]
        for name in names:
            if app.remove_owner(name):
                app.info("%s: removed" % name)
        if removed_now and app.state.owners:
            # the hook does not bring a family back the user took out
            ur = app.state.data.setdefault("user_removed", [])
            ur.extend(n for n in removed_now if n not in ur)
            app.state.save()
        app.sync_niri()
        return
    app.check_backups(["niri"] + app.state.families() if keep_hook
                      else list(app.state.owners))
    if keep_hook:
        _park_adopted(app, ["niri"] + app.state.families())
    else:
        app.full_remove = True
    if "niri" in app.state.owners:
        app.remove_owner("niri")
        app.info("niri: removed")
    for name in app.state.families():
        app.remove_owner(name)
        app.info("%s: removed" % name)
    if "hook" in app.state.owners and not keep_hook:
        from . import hook
        hook.remove(app)
    if not keep_hook and set(app.state.owners) == {"settings"}:
        # nothing else left: the settings.json appglass created goes too
        app.remove_owner("settings")
        app.info("settings: removed")
    if not keep_hook and "parked" in app.state.data:
        # only now: a remove that stops half way leaves the glass to be set
        # up again, which adopts the parked hand files again
        del app.state.data["parked"]
        app.state.save()
    from . import learn, engine, rescue
    if learn.forget(app.env):
        app.info("learned: cache removed")
    engine.destroy(app.env)
    if not keep_hook and rescue.drop(app.env):
        # last: a sweep runs this from the copy (every module it needs is
        # imported by now)
        app.info("rescue: %s removed" % app.env.tilde(rescue.path(app.env)))


def _park_adopted(app, names):
    """Glass off (the plugin's switch): remember the adopted files of names
    (owner, sha256 of the hand bytes remove gives back) so that glass on
    adopts them again instead of skipping their families as conflicts."""
    parked = app.state.data.setdefault("parked", {})
    for n in names:
        for p, rec in app.state.owners.get(n, {}).get("files", {}).items():
            if rec.get("adopted"):
                parked[p] = {"owner": n, "sha256": rec.get("orig_sha256")}
    if not parked:
        del app.state.data["parked"]


def _parked_unchanged(p, rec):
    """A parked file still holds the bytes glass off handed back (what glass
    on needs to adopt it again)."""
    return (os.path.isfile(p) and not os.path.islink(p)
            and sha(_read(p)) == rec.get("sha256"))


def _adopt_parked(app, dry_run):
    """Glass on again: each file glass off handed back is adopted again when
    it still holds the bytes it had then; one changed since stays the
    user's (its family then skips it as a conflict, as status says). An
    owner whose family is off or not installed stays parked."""
    parked = app.state.data.get("parked")
    if not parked:
        return
    by_owner = {}
    for p, rec in sorted(parked.items()):
        by_owner.setdefault(rec.get("owner"), []).append(p)
    for owner, paths in sorted(by_owner.items()):
        fam = app.families.get(owner)
        if fam is not None and not (app.installed(fam) and _family_enabled(app, owner)):
            continue
        # a file the same owner already holds again (appglass adopt while
        # off) is fine; each other one is adopted again on its own
        for p in paths:
            if app.state.owner_of(p) == owner:
                continue
            t = app.env.tilde(p)
            if app.state.owner_of(p) is None and _parked_unchanged(p, parked[p]):
                adopt_path(app, p, owner, dry_run=dry_run)
                app.info("adopt: %s %s (owner %s, as before glass off)"
                         % ("would adopt again" if dry_run else "adopted again", t, owner))
            else:
                app.warn("%s: %s changed while glass was off; left as is (appglass "
                         "adopt hands it over)" % (owner, t))
    if dry_run:
        return
    for owner, paths in by_owner.items():
        fam = app.families.get(owner)
        if fam is None or (app.installed(fam) and _family_enabled(app, owner)):
            for p in paths:
                del parked[p]
    if not parked:
        del app.state.data["parked"]
    app.state.save()


def _shown_files(o):
    """The files of an owner that status lists: not the hand pieces it
    retired (deleted, only remove puts them back)."""
    return sorted(f for f, r in (o or {}).get("files", {}).items()
                  if not (isinstance(r, dict) and r.get("retired")))


def _note_needs(app, name, needs, dry_run):
    """The build needs a family missed in its apply (shims.MissingTools),
    kept for `appglass deps` and the plugin; none once it applies."""
    from . import engine
    if dry_run:
        return
    st = engine.store(app)
    st.set_needs(name, needs)
    st.save()


def build_needs(app):
    """What the shims that could not be built need (shims.MissingTools):
    the needs still missing here, their packages and the install argv
    (None: no known package manager), the families and apps waiting."""
    from . import engine, shims
    st = engine.store(app)
    want, who = set(), set()
    for name, needs in st.data["needs"].items():
        fam = app.families.get(name)
        if fam is not None and app.installed(fam):
            want.update(needs)
            who.add(name)
    for key, a in st.data["apps"].items():
        v = a.get("verify") or {}
        if v.get("result") == "unverifiable" and isinstance(v.get("needs"), list):
            want.update(v["needs"])
            who.add(key)
    miss = shims.missing(app.env, sorted(want)) if want else []
    return {"missing": miss, "packages": shims.packages(app.env, miss),
            "install": shims.install_argv(app.env, miss),
            "waiting": sorted(who) if miss else []}


def cmd_deps(app, install=False):
    """Show the build tools the shims miss; install: through pkexec and the
    package manager, then the checks that waited for them are queued."""
    from . import shims
    d = build_needs(app)
    if not d["missing"]:
        app.info("deps: nothing missing")
        return 0
    app.info("deps: %s missing (for %s)" % (", ".join(shims.TOOL_NAMES.get(n, n)
                                                        for n in d["missing"]),
                                             ", ".join(d["waiting"])))
    if not d["install"]:
        app.info("deps: no known package manager (dnf, apt-get, pacman): install them by hand")
        return 1 if install else 0
    app.info("deps: %s" % " ".join(d["install"]))
    if not install:
        return 0
    try:
        r = app.env.run(d["install"], timeout=1800)
    except (OSError, subprocess.TimeoutExpired) as ex:
        raise AppglassError("deps: %s did not run: %s" % (d["install"][1], ex))
    if r.returncode != 0:
        raise AppglassError("deps: %s exited with status %d: %s" % (
            " ".join(d["install"][:2]), r.returncode, (r.stderr or r.stdout).strip()[-500:]))
    # the engine pass queues the checks that now can run and starts them
    lockf, created = _lock(app.env)
    try:
        app._engine_store = app._engine_records = None
        _engine_pass(app, False)
    finally:
        _unlock(app.env, lockf, created, app)
    app.info("deps: installed %s" % " ".join(d["packages"]))
    return 0


def cmd_status(app):
    env, st = app.env, app.state
    p = app.info
    p("sandbox:  %s" % (env.sandbox or "-"))
    p("colours:  %s (%s)" % (app.palette.source or "none", app.palette.mode))
    lv = app.levels
    p("levels:   content %.2f (%d)  bars %.2f (%d)  popups 1.0 (255)"
      % (lv.content, lv.content8, lv.bar, lv.bar8))
    renders = {}
    for name in sorted(app.families):
        fam = app.families[name]
        inst = "installed" if app.installed(fam) else "not installed"
        o = st.owners.get(name)
        if o:
            files = ", ".join(_shown_files(o))
            r = renders[name] = family_render(app, name)
            how = " (%s)" % render_says(r) if r else ""
            p("%-10s %s, applied%s: %s" % (name, inst, how, files))
        else:
            p("%-10s %s, not applied" % (name, inst))
    for name in CORE_OWNERS:
        o = st.owners.get(name)
        p("%-10s %s" % (name, ("applied: " + ", ".join(sorted(o["files"]))) if o else "not applied"))
    try:
        routes = app_routes(app, renders=renders, note_removed=True)
    except Exception as ex:  # status must not die on a detection bug
        app.warn("detect failed: %s" % ex)
        routes = []
    if routes:
        p("apps:")
        for r, route in routes:
            p("  %-34s %-12s %-16s %-9s %s" % (r["key"][:34], r["toolkit"], route["adapter"],
                                             route["effective"], route["reason"]))
    for h in hand_files(app):
        if h["status"] not in ("absent", "retired"):
            p("hand file %s: %s (%s)" % (h["path"], h["status"], h["adapter"] or "no adapter"))


def family_render(app, name):
    """(gpu | cpu | off, why) for an applied family with a render_route(env, owner)
    (the route its wrapper takes), else None"""
    fam, o = app.families.get(name), app.state.owners.get(name)
    if o is None or not hasattr(fam, "render_route"):
        return None
    try:
        return fam.render_route(app.env, o)
    except Exception as ex:   # status must not die on it
        app.warn("%s: render check failed: %s" % (name, ex))
        return None


def render_says(rd):
    """the words for a family_render() result: "renders on the GPU: why",
    or for off "starts plain, without glass: why"."""
    route, why = rd
    says = "starts plain, without glass" if route == "off" else "renders on the %s" % route.upper()
    return says + (": " + why if why else "")


def app_routes(app, records=None, renders=None, note_removed=False):
    """[(record, route)] for every installed, shown app: route = adapters.resolve();
    a glass app whose family says where it renders gets "render" and the
    reason says it. renders: {family: family_render()} already asked (the
    probe behind it takes about 0.1 s), else asked here. note_removed (status):
    an app of a family the user took out (remove --only) says so, not glass."""
    from . import adapters, engine
    records = detected(app) if records is None else records
    g = engine.Gate(app)
    removed = set(app.state.data.get("user_removed") or ()) if note_removed else set()
    out = []
    for r in records:
        if not r.get("installed") or r.get("nodisplay"):
            continue
        route = adapters.resolve(r, app.families, app.settings, gate=g)
        fam = route.get("family")
        if fam and route["effective"] == "glass" and not app.installed(app.families[fam]):
            route.update(effective="fallback", reason="family %s: not installed" % fam,
                         state="opaque")
        skip = getattr(app.families.get(fam), "skip_reason", None) if fam else None
        why = skip(app.env, r) if skip and route["effective"] == "glass" else None
        if why:
            route.update(effective="fallback", reason="family %s: %s" % (fam, why),
                         state="opaque")
        if fam in removed and fam not in app.state.owners and route["effective"] == "glass":
            route.update(effective="fallback", reason="family %s removed (appglass apply "
                         "--only %s sets it up again)" % (fam, fam))
        fm = app.families.get(fam)
        # a family that edits a launcher of yours with no system one (USER_LAUNCHER)
        hand = (hand_launcher(app, r) if fam and route["effective"] == "glass"
                and getattr(fm, "LAUNCHER", False)
                and not (r.get("user_only") and getattr(fm, "USER_LAUNCHER", False)) else None)
        if hand:
            t = app.env.tilde(hand)
            route.update(effective="fallback", state="opaque", hand=t,
                         reason="%s is a hand-made launcher: the app runs plain (%s)"
                                % (t, hand_remedy(app, hand)))
        rd = None
        if fam and route["effective"] == "glass":
            rd = renders[fam] if renders is not None and fam in renders else family_render(app, fam)
        if rd:
            route.update(render=rd[0], reason="%s, %s" % (route["reason"], render_says(rd)))
        out.append((r, route))
    return out


def hand_remedy(app, path):
    """How to hand the hand-made file path over: adopt for a file appglass
    knows (HAND_FILES: backed up, restored on remove), else move it away."""
    from . import adapters
    t = app.env.tilde(path)
    if any(os.path.join(app.env.home, rel) == path for rel, _, _ in adapters.HAND_FILES):
        return "appglass adopt %s hands it to appglass, backed up" % t
    return "move %s away and apply: appglass writes its own from the system launcher" % t


def hand_launcher(app, rec):
    """The launcher of yours in the place of the one a launcher family
    writes for rec ($XDG_DATA_HOME/applications/<desktop_id>: not owned by
    appglass, not parked, or a symlink), which apply leaves as it is (see
    Context.desktop_override), else None."""
    did = rec.get("desktop_id")
    if not did:
        return None
    p = os.path.abspath(os.path.join(app.env.data_home, "applications", did))
    if os.path.islink(p):
        return p
    if not os.path.lexists(p) or app.state.owner_of(p) is not None:
        return None
    parked = app.state.data.get("parked") or {}
    if p in parked and _parked_unchanged(p, parked[p]):
        return None
    return p


def hand_files(app):
    """The hand-made files appglass knows: [{path, adapter, what, exists,
    status}] with status adopted | owned | parked | conflict | absent.
    parked: adopted, handed back by glass off, unchanged since; glass on
    adopts it again, so it is not in the way. One changed since (glass on
    leaves it as is, _adopt_parked decides per file) is a conflict."""
    from . import adapters
    env, st = app.env, app.state
    parked = st.data.get("parked") or {}
    out = []
    for rel, adapter, what in adapters.HAND_FILES:
        p = os.path.join(env.home, rel)
        owner = st.owner_of(p)
        rec = st.owners.get(owner, {}).get("files", {}).get(p) if owner else None
        if rec and rec.get("retired") and not os.path.lexists(p):
            status = "retired"
        elif rec and rec.get("adopted"):
            status = "adopted"
        elif owner:
            status = "owned"
        elif p in parked and _parked_unchanged(p, parked[p]):
            status = "parked"
        elif os.path.lexists(p):
            status = "conflict"
        else:
            status = "absent"
        impl = adapter == "hook" or (bool(adapter) and adapters.BY_NAME[adapter].implemented)
        out.append({"path": env.tilde(p), "adapter": adapter, "what": what,
                    "implemented": impl, "owner": owner, "status": status})
    return out


def status_doc(app):
    from . import adapters, engine, hook
    st, lv = app.state, app.levels
    fams, renders = {}, {}
    for name in sorted(app.families):
        o = st.owners.get(name)
        fams[name] = {"installed": app.installed(app.families[name]),
                      "enabled": _family_enabled(app, name),
                      "applied": [app.env.tilde(f) for f in _shown_files(o)] if o else []}
        rd = renders[name] = family_render(app, name)
        if rd:
            fams[name].update(render=rd[0], render_why=rd[1])
    core_owners = {n: sorted(app.env.tilde(f) for f in st.owners[n]["files"])
                   if n in st.owners else [] for n in CORE_OWNERS}
    hands = hand_files(app)
    # family -> its hand-made files appglass does not own (the plugin shows
    # them as a conflict on the app's row)
    clash = {}
    for (rel, adapter, _), h in zip(adapters.HAND_FILES, hands):
        if h["status"] == "conflict" and adapter in adapters.BY_NAME:
            fam = adapters.hand_family(adapters.BY_NAME[adapter], rel, app.families)
            if fam:
                clash.setdefault(fam, []).append(h["path"])
    apps = []
    counts = {}
    for r, route in app_routes(app, renders=renders, note_removed=True):
        counts[route["effective"]] = counts.get(route["effective"], 0) + 1
        own = (app.settings.get("apps", {}).get(r["key"]) or {}).get("route")
        conflicts = list(clash.get(adapters.family_for(r, app.families), []))
        hand = route.pop("hand", None)
        if hand and hand not in conflicts:
            conflicts.append(hand)
        if route.get("injected") and route.get("state") == "opaque" and \
                (route.get("reason") or "").startswith(engine.COULD_NOT):
            # the check cannot judge it and you did not switch it on: the
            # switch shows off, switching it on gives the glass (your on)
            route["enabled"] = False
        apps.append(dict({"key": r["key"], "name": r["name"], "toolkit": r["toolkit"],
                          "app_ids": r["app_ids"], "source": r.get("source", "desktop"),
                          "routes": adapters.routes(r, app.families), "route": own or None,
                          "conflicts": conflicts},
                         **route))
    return {
        "version": 1,
        "enabled": app.settings["enabled"],
        "settings_error": app.settings_error,
        "levels": {"content": lv.content, "bar": lv.bar},
        "fallback": app.settings["fallback"],
        "families": fams,
        "core": core_owners,
        "apps": apps,
        "summary": dict(sorted(counts.items())),
        "hand_files": hands,
        "adapters": [a.as_dict() for a in adapters.CATALOGUE],
        # hook install ran on this machine (the plugin's seeded flag can come
        # from another one, with a copied or restored DMS config)
        "hook": hook.installed(app),
        # the build tools the shims miss (Settings > Advanced installs them)
        "needs": build_needs(app),
    }


def cmd_get(app, key=None):
    from . import settings as _settings
    try:
        v = _settings.get_key(app.settings, key or "")
    except _settings.SettingsError as ex:
        raise AppglassError("get: %s" % ex)
    print(json.dumps(v, indent=2, sort_keys=True), file=app.out)


def _refuse_if_plugin(app):
    from . import settings as _settings
    if _settings.plugin_active(app.env):
        raise AppglassError("settings are managed by the DMS plugin App Glass (%s): "
                            "change them in DMS Settings > Plugins > App Glass"
                            % app.env.tilde(_settings.plugin_dir(app.env)))


def cmd_set(app, key, value, apply_after=False):
    from . import settings as _settings
    _refuse_if_plugin(app)
    refuse_orphans(app)
    if app.settings_error:
        raise AppglassError("settings.json is invalid (%s); delete it to start "
                            "from the defaults" % app.settings_error)
    try:
        new = _settings.set_key(app.settings, key, _settings.parse_value(value))
    except _settings.SettingsError as ex:
        raise AppglassError("set %s: %s" % (key, ex))
    changed = save_settings(app, new)
    _reload_settings(app, new)
    app.info("%s = %s%s" % (key, json.dumps(_settings.get_key(new, key)),
                            "" if changed else " (unchanged)"))
    if apply_after:
        cmd_apply_all(app)


def save_settings(app, s):
    """settings.json saved (validated, atomic). One appglass creates is
    recorded in state.json (owner settings, with the dirs it made) so a full
    remove takes it out again; one that was there before stays the user's.
    Returns True when the bytes changed."""
    from . import settings as _settings
    p = _settings.path(app.env)
    owner = app.state.owner_of(p)
    if owner is None and os.path.lexists(p):
        if _read(p) != _settings.dumps(_settings.validate(s)).encode("utf-8"):
            app.snapshot(p)
        return _settings.save(app.env, s)
    if owner not in (None, "settings"):
        raise AppglassError("%s is recorded as appglass '%s''s" % (app.env.tilde(p), owner))
    ctx = app.ctx("settings")
    ctx.write_owned(p, _settings.dumps(_settings.validate(s)))
    return bool(app.commit(ctx))


def _reload_settings(app, s):
    app.settings, app.settings_error = s, None
    app.levels = Levels.from_env(app.env, s)


def cmd_sync(app, settings_file, dry_run=False, no_switch=False):
    """The DMS plugin's call: validate the full settings, save, apply.
    no_switch (the plugin's start sync: its stored data, which may have
    drifted from settings.json): what differs is no switch of the user's,
    nothing is taken out; a switch whose sync did not finish (sync_pending)
    still is one."""
    from . import settings as _settings
    try:
        with open(settings_file, "rb") as f:
            obj = json.loads(f.read().decode("utf-8"))
        new = _settings.validate(obj)
    except FileNotFoundError:
        raise AppglassError("sync: %s not found" % settings_file)
    except (ValueError, UnicodeDecodeError) as ex:
        raise AppglassError("sync: %s rejected, nothing saved: %s" % (settings_file, ex))
    refuse_orphans(app)
    app.event = True    # the plugin runs it on load, reload and re-seed too
    # what the user switched in this sync (against the saved settings, or
    # the ones a sync that did not finish found): only that takes files out;
    # the same settings again remove nothing
    st = app.state
    prev = st.data.get("sync_pending") or {
        "enabled": app.settings.get("enabled", True),
        "on": sorted(n for n in app.families if _family_enabled(app, n))}
    was_on, on = prev["enabled"], set(prev["on"])
    switch = not no_switch or "sync_pending" in st.data
    if dry_run:
        app.info("settings: would save %s" % app.env.tilde(_settings.path(app.env)))
    else:
        if st.owners and "sync_pending" not in st.data:
            st.data["sync_pending"] = prev    # kept until this sync finishes
            st.save()
        if save_settings(app, new):
            app.info("settings: saved %s" % app.env.tilde(_settings.path(app.env)))
    _reload_settings(app, new)
    app.switched_off = {n for n in on if not _family_enabled(app, n)}
    if not switch and (app.switched_off or (was_on and not new["enabled"])):
        app.warn("sync: %s off in the plugin's settings: nothing taken out (a start "
                 "sync is not a switch; switch it off again, or run appglass remove)"
                 % ("glass" if was_on and not new["enabled"]
                    else ", ".join(sorted(app.switched_off))))
        app.switched_off = set()
        was_on = was_on and new["enabled"]
    if not new["enabled"]:
        # the hook stays: it applies nothing while glass is off, and turning
        # glass on again from the plugin brings the regeneration back with it
        if dry_run:
            app.info("glass off: would remove every appglass file but the hook"
                     if was_on else "glass is off: nothing to remove")
        elif was_on:
            with app.user_action():     # the user's switch
                cmd_remove(app, keep_hook=True)
        else:
            app.info("glass is off: nothing to remove (appglass remove takes "
                     "the files out)")
    else:
        cmd_apply_all(app, dry_run=dry_run)
    if not dry_run and app.state.data.pop("sync_pending", None) is not None:
        app.state.save()     # finished: the next sync switches against these
    from . import hook, rescue
    if not dry_run and hook.installed(app):
        hook.refresh(app)       # an update of the repo: the units follow
        rescue.refresh(app)     # an update of the CLI: the sweep's copy follows


def adopt_owner(app, adapter, path=""):
    """The owner name that takes the hand file path of adapter, or None."""
    from . import adapters
    if adapter == "hook":
        return "hook"         # the sync units and script: appglass hook install
    a = adapters.BY_NAME.get(adapter) if adapter else None
    if a is None:
        return None
    if a.NAME == "niri-fallback":
        return "niri"
    return adapters.hand_family(a, os.path.relpath(path, app.env.home) if path else "",
                                app.families)


def adopt_path(app, p, owner, dry_run=False):
    """Record p (a regular file) as owner's, backed up: an owned file that
    remove restores byte-identical (bytes and mode). A dry run records it in
    memory only (no backup, state.json never saved), so the apply dry run
    that follows shows what the owner would write over it."""
    env, st = app.env, app.state
    p = os.path.abspath(p)
    other = st.owner_of(p)
    if other is not None:
        raise Conflict("%s is managed by appglass '%s'" % (env.tilde(p), other))
    if os.path.islink(p) or not os.path.isfile(p):
        raise Conflict("%s is not a regular file" % env.tilde(p))
    env.guard(p)
    env.guard(st.path)
    cur = _read(p)
    if dry_run:
        st.dry = True
        backup = {"backup": None, "orig_sha256": sha(cur)}
    else:
        backup = app.backup(p, cur)
    o = st.owners.setdefault(owner, {"files": {}, "dirs": []})
    o.setdefault("files", {})[p] = dict(backup, kind="modified", how="owned",
                                       sha256=sha(cur), adopted=True, orig_mode=_mode(p))
    if owner == "hook" and not dry_run:
        # hand-made units: hook remove keeps the ones enabled now enabled
        from . import hook
        sd = hook.record_enabled(app, dict(o.get("systemd") or {}))
        if sd:
            o["systemd"] = sd
    st.save()
    return p


def cmd_adopt(app, paths=None, dry_run=False):
    """Hand the known hand-made files to appglass: each is backed up and
    recorded as its owner's (restored byte-identical on remove); the owner
    regenerates it on the next apply. Returns the adopted paths."""
    env, st = app.env, app.state
    from . import adapters
    refuse_orphans(app)
    known = {os.path.join(env.home, rel): h
             for (rel, _, _), h in zip(adapters.HAND_FILES, hand_files(app))}
    if paths:
        todo = []
        for p in paths:
            ap = os.path.join(env.home, p[2:]) if p.startswith("~/") else os.path.abspath(p)
            if ap not in known:
                raise AppglassError("adopt: %s is not a hand-made file appglass knows "
                                    "(appglass status lists them)" % env.tilde(ap))
            todo.append(ap)
    else:
        todo = [p for p, h in sorted(known.items()) if h["status"] == "conflict"]
    done = []
    verb = "would adopt" if dry_run else "adopted"
    for p in todo:
        h = known[p]
        t = env.tilde(p)
        if h["status"] in ("adopted", "owned"):
            app.info("adopt: %s is already appglass's (%s)" % (t, h["owner"]))
            continue
        if h["status"] == "absent":
            app.info("adopt: %s does not exist" % t)
            continue
        owner = adopt_owner(app, h["adapter"], p)
        if owner is None:
            app.warn("adopt: %s: its owner (%s) is not implemented yet; left as is"
                     % (t, h["adapter"] or "no adapter"))
            continue
        if os.path.islink(p) or not os.path.isfile(p):
            app.warn("adopt: %s is not a regular file; left as is" % t)
            continue
        adopt_path(app, p, owner, dry_run=dry_run)
        app.info("adopt: %s %s (owner %s, original backed up)" % (verb, t, owner))
        done.append(p)
    _enable_adopted(app, done, dry_run)
    _replace_hand_sync(app, done, dry_run)
    return done


def _replace_hand_sync(app, adopted, dry_run):
    """The hand-made sync script and units adopted: hook install replaces
    them in the same run. Left as they are, the hand script would keep
    running the hand pieces the families retire (appglass-vencord) and
    editing the launchers they own (vlc.desktop)."""
    from . import hook
    if hook.installed(app):
        return
    if any(app.state.owner_of(p) == "hook" for p in adopted):
        # the other hand-made sync files (adopt named one by path) go with
        # it: hook install writes every unit and script, and stops at one
        # that is not appglass's
        verb = "would adopt" if dry_run else "adopted"
        for h in hand_files(app):
            q = os.path.join(app.env.home, h["path"][2:]) if h["path"].startswith("~/") \
                else h["path"]
            if h["adapter"] == "hook" and h["status"] == "conflict" and q not in adopted \
                    and os.path.isfile(q) and not os.path.islink(q):
                adopt_path(app, q, "hook", dry_run=dry_run)
                app.info("adopt: %s %s (owner hook, original backed up: hook install "
                         "replaces it)" % (verb, h["path"]))
        app.info("adopt: %s the hand-made sync script and units with the hook"
                 % ("would replace" if dry_run else "replacing"))
        hook.install(app, dry_run=dry_run)
        if dry_run:
            app.hook_planned = True
        return
    sync = hook.sync_path(app.env)
    if os.path.lexists(sync) and adopted:
        app.warn("adopt: the hand-made %s still runs; appglass adopt %s (or appglass "
                 "hook install) replaces it" % (app.env.tilde(sync), app.env.tilde(sync)))


def _enable_adopted(app, paths, dry_run):
    """Adopting the hand files of an opt-in family (a shim the user set up by
    hand) switches it on in settings.json: they were already in use, and
    an apply would otherwise give them back at once."""
    from . import engine, settings as _settings
    names = []
    for p in paths:
        o = app.state.owner_of(p)
        if o in app.families and getattr(app.families[o], "OPT_IN", False) \
                and (not _family_enabled(app, o) or engine.family_gate(app, o)) \
                and o not in names:
            names.append(o)
    if not names:
        return
    if _settings.plugin_active(app.env):
        app.warn("adopt: %s stay off: switch them on in the DMS plugin App Glass"
                 % ", ".join(names))
        return
    new = app.settings
    for n in names:
        new = _settings.set_key(new, "apps.%s.enabled" % n, True)
    if not dry_run:
        save_settings(app, new)
    _reload_settings(app, new)
    app.info("adopt: %s %s = true (%s)"
             % ("would set" if dry_run else "set",
                ", ".join("apps.%s.enabled" % n for n in names),
                app.env.tilde(_settings.path(app.env))))


def warn_hand_files(app):
    if getattr(app, "hand_files_reported", False):
        return          # apply --all --adopt said it per file already
    for h in hand_files(app):
        if h["status"] != "conflict":
            continue
        t = h["path"]
        if adopt_owner(app, h["adapter"], os.path.join(app.env.home, t[2:])
                       if t.startswith("~/") else t):
            app.warn("%s is a hand-made file (%s); appglass leaves it alone until "
                     "appglass adopt %s" % (h["path"], h["what"], h["path"]))
        else:
            app.warn("%s is a hand-made file (%s); its owner (%s) is not implemented "
                     "yet, left alone" % (h["path"], h["what"], h["adapter"] or "none"))


def _reads_gtk4_css(r):
    """A host GTK4 app (not as root): it reads the global gtk.css, the
    glass CSS, whatever its route (a game too)."""
    if r.get("flatpak") or "root" in (r.get("classes") or {}):
        return False
    return r.get("toolkit") in ("gtk4", "gtk4-adw") or any(
        re.search(r"-> gtk4(-adw)?$", e) for e in r.get("evidence") or ())


def _niri_ids(routes, env=None):
    """(fallback ids, games ids, glass ids, kept) for the niri blocks. A host
    GTK4 app held opaque goes in the glass block, not the games block: its
    background is the glass CSS (with the blur off it would be see-through
    over nothing, under the global opacity it would fade twice).

    kept: the apps no family lists (generic) switched off on their own, on
    a Native route. Their glass stays while their family is applied (a host
    GTK4 app reads the global gtk.css; the launcher of another stays until
    a typed apply takes it out), so niri.sync moves them to the glass block
    while it does: {"ids", "family", "file"} (file: the launcher, None for
    the global gtk.css). A listed app switched off is covered by its
    family's own glass line (niri.render keeps it out of the fallback)."""
    from . import niri
    fb, games, glass, kept = [], [], [], []
    for r, route in routes:
        if route["effective"] == "fallback":
            fb.extend(x for x in r["app_ids"] if x not in fb)
            if (route.get("reason") == "off in settings" and route.get("generic")
                    and route.get("family") and not route.get("injected") and r["app_ids"]):
                css = route["family"] == "gtk4" and _reads_gtk4_css(r)
                kept.append({"ids": list(r["app_ids"]), "family": route["family"],
                             "file": None if css or env is None
                             else env.data_path("applications", r["desktop_id"])})
        elif route["effective"] == "opaque" and _reads_gtk4_css(r):
            glass.extend(x for x in r["app_ids"] if x not in glass)
        elif route["effective"] == "opaque":
            games.extend(x for x in r["app_ids"]
                         if x not in games and not niri.is_game_id(x))
    return fb, games, glass, kept


def cmd_apply_all(app, dry_run=False, adopt=False):
    """apply for every detected app with a working adapter: the families,
    the niri fallback (detected fallback apps get the value-mode block) and
    games (opaque); hand files adopted first with --adopt."""
    refuse_orphans(app)
    if app.settings_error:
        raise AppglassError("settings.json is invalid (%s)" % app.settings_error)
    if not app.settings.get("enabled", True):
        # parked files stay parked: glass on (the plugin's switch) adopts them
        app.info("glass is off in settings.json (enabled false): nothing applied "
                 "(appglass remove takes the files out)")
        return
    routes = app_routes(app)
    app.fallback_ids, app.game_ids, app.glass_ids, app.kept_ids = _niri_ids(routes, app.env)
    counts = {}
    for r, route in routes:
        counts[route["effective"]] = counts.get(route["effective"], 0) + 1
    app.info("apps: %s" % ", ".join("%d %s" % (n, k) for k, n in sorted(counts.items())))
    for r, route in routes:
        app.info("  %-34s %-12s %-16s %-9s %s" % (r["key"][:34], r["toolkit"], route["adapter"],
                                                route["effective"], route["reason"]))
    _adopt_parked(app, dry_run)
    if adopt:
        # a dry run adopts in memory only: the apply dry run below then shows
        # what each owner would write over the adopted files
        cmd_adopt(app, None, dry_run=dry_run)
        app.hand_files_reported = True
    cmd_apply(app, dry_run=dry_run)


# ---------------------------------------------------------------- safety floor

# what appglass writes into its own files (the generated headers, the hook
# section, the shims and units, the launchers it points at a wrapper or
# starts with its environment); a hand file counts only as the stub of an
# adopted one
# (-vibrancy: the old fade daemon's wrapper, hooks before 0.1.4)
MARK = re.compile(rb"(?i)appglass(?::|-sync:|-vibrancy:| for | hook)"
                  rb"|(?-i:\bAPPGLASS_[A-Z]+=)|/bin/appglass-[A-Za-z0-9]")
ADOPTED_MARK = b"appglass adopted it"
# what hook install writes in the wrappers it puts in ~/.local/bin (paths a
# hand-made wrapper may have taken before)
HOOK_MARK = b"written by appglass hook install"


# what the probe answers for a binary that is not there (_as_if_installed):
# never a real path, so a family that runs it gets an OSError
PROBE_BIN = "/nonexistent/appglass-probe"


@contextlib.contextmanager
def _as_if_installed(app):
    """While state.json is lost, every app counts as installed for the
    probe: its binary on PATH, its flatpak there. An uninstall takes the
    binary, the system launcher and the flatpak, and keeps the files
    appglass wrote for the app (its launcher override, ~/.var/app): the
    families plan them only for an app they find."""
    from . import detect
    env = app.env
    which, flatpak_app = env.which, detect.flatpak_app

    def probe_which(cmd):
        return which(cmd) or (os.path.join(PROBE_BIN, os.path.basename(cmd)) if cmd else None)

    def probe_flatpak(e, app_id):
        info = flatpak_app(e, app_id)
        if info is None and app_id:
            info = {"installation": "user", "dir": PROBE_BIN, "files": PROBE_BIN,
                    "name": app_id}
        return info
    env.which = probe_which
    detect.flatpak_app = probe_flatpak
    try:
        yield
    finally:
        del env.which
        detect.flatpak_app = flatpak_app


class _ProbeCtx(Ctx):
    """A family's plan made only to learn the paths it writes, while
    state.json is missing: no ownership check, nothing built or read
    from the system launchers."""

    probe = True

    def write_owned(self, path, text, meta=None, mode=None):
        # the bytes too: a hand path holding exactly what appglass renders
        # there is appglass's (adopt --rescue)
        data = text.encode("utf-8") if isinstance(text, str) else bytes(text)
        return self._add(os.path.abspath(path), Op("owned", data))

    def desktop_override(self, desktop_id, fn):
        # the launcher as apply renders it from the system one: a hand path
        # holding exactly these bytes is appglass's (adopt --rescue)
        dest = os.path.join(self.env.data_home, "applications", desktop_id)
        src = self.system_desktop(desktop_id)
        if src is None:
            # the app uninstalled since apply: the launcher appglass wrote
            # stays. Its marker tells, or (a hand path) that fn renders it
            # exactly from the text it holds minus a run of Exec= words
            if not os.path.isfile(dest) or os.path.islink(dest):
                return None
            return self.write_owned(dest, _unrendered(fn, _read(dest)) or "")
        try:
            text = fn(_read(src).decode("utf-8", "replace"))
        except Exception:
            text = ""
        return self.write_owned(dest, text)

    def artifact(self, name, build, stamp, dest=None, mode=None):
        # never built here: the bytes are not known (data None in _engine_ops)
        path = self.write_owned(dest or os.path.join(self.cache_dir, name), "")
        self.ops[path].meta = {"artifact": True}
        return path

    def edit_text(self, path, fn, undo=None):
        # the fn too: what it makes of an empty file is what a file
        # appglass created by editing holds of its own (adopt --rescue)
        self.fns = getattr(self, "fns", {})
        self.fns[os.path.abspath(path)] = fn
        return Ctx.edit_text(self, path, fn, undo)

    def read_text(self, path):
        # the files a family reads (DMS's dank-colors.css): a file at one of
        # its paths that is that file, or a plain copy of it, is not proof
        # that appglass wrote it (adopt --rescue)
        p = os.path.abspath(path)
        if p not in self.ops and os.path.isfile(p):
            self.app._probe_reads[p] = _read(p)
        return Ctx.read_text(self, path)


def _unrendered(fn, data):
    """data (a launcher) when fn renders exactly it from a text that differs
    from it only by one run of words taken out of its Exec= lines (the
    prefix or the flags a family puts in): the system launcher it was made
    from, read back. None when no such text is found."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    lines = text.splitlines(True)
    execs = [i for i, ln in enumerate(lines) if ln.startswith("Exec=")]
    if not execs:
        return None
    words = lines[execs[0]][5:].rstrip("\r\n").split(" ")

    def cut(ln, run):
        body = ln[5:].rstrip("\r\n")
        ws = body.split(" ")
        for k in range(len(ws) - len(run) + 1):
            if ws[k:k + len(run)] == run:
                return "Exec=" + " ".join(ws[:k] + ws[k + len(run):]) + ln[5 + len(body):]
        return ln
    for i in range(len(words)):
        for j in range(len(words), i, -1):
            run = words[i:j]
            if j - i == len(words) or not any(run):
                continue
            phantom = list(lines)
            for n in execs:
                phantom[n] = cut(lines[n], run)
            try:
                if fn("".join(phantom)) == text:
                    return data
            except Exception:
                continue
    return None


def _engine_plan(app):
    """{path: undo} for every path appglass would write here; undo(text)
    takes appglass's lines out of a file it edits (None for the others)."""
    return {p: (undo if kind == "edit" else None)
            for p, (owner, kind, undo, fn, data, keys) in _engine_ops(app).items()}


def _engine_ops(app):
    """{path: (owner, kind, undo, fn, data, keys)} for every path appglass
    would write here: kind owned | edit | json | retire; for an edit,
    undo(text) takes appglass's lines out and fn(text) puts them in; data
    is what an owned file would hold (b"" when not known, None for a build), keys the keys a
    json merge sets. Every family is probed, installed or not: with the
    state lost, the files of an app uninstalled since apply are still
    appglass's (the refusal, doctor and adopt --rescue look at them)."""
    from . import hook, niri
    env = app.env
    paths = {}
    warn, dry, app.warn, app.dry_run = app.warn, app.dry_run, (lambda m: None), True
    # every command scans the same paths: a hook run's families skip the
    # launchers no record names (the user's), and with state.json lost
    # that is every launcher appglass wrote
    hooked, recs = getattr(app, "from_hook", False), getattr(app, "_engine_records", None)
    app.from_hook = False
    app._probe_reads = {}
    from . import engine
    try:
        here = {name: app.installed(fam) for name, fam in app.families.items()}
        app._probe_here = {n for n, v in here.items() if v}
        try:
            engine.records(app)     # the real records, before the probe widens
        except Exception:
            pass
        for name, fam in sorted(app.families.items()):
            ctx = _ProbeCtx(app, name)
            try:
                with _as_if_installed(app):
                    fam.apply(ctx)
            except Conflict:
                pass            # the family skips here (apply says why)
            except Exception as ex:
                if here[name]:
                    warn("%s: probe failed (%s: %s); the files it writes after that "
                         "are not checked" % (name, type(ex).__name__, ex))
            for p, op in ctx.ops.items():
                undo = (op.undo or app._undo_for(name, p)) if op.kind == "edit" else None
                data = op.data if op.kind == "owned" else b""
                if (op.meta or {}).get("artifact"):
                    data = None     # a build: its bytes are not known here
                paths[p] = (name, op.kind, undo, getattr(ctx, "fns", {}).get(p), data, op.keys)
    finally:
        app.warn, app.dry_run, app.from_hook = warn, dry, hooked
        if recs is None:
            app._engine_records = None  # memoised without the hook's cache write
    cfg = niri.config_path(env)
    paths[cfg] = ("niri", "edit", niri.strip_include, niri.add_include, b"", None)
    paths[os.path.join(os.path.dirname(cfg), niri.FILE)] = ("niri", "owned", None, None,
                                                            b"", None)
    for n in hook.UNITS + tuple(hook.LEGACY_UNITS):
        paths[hook.unit_path(env, n)] = ("hook", "owned", None, None,
                                         hook.unit_render(env, n), None)
    legacy_bin = hook.legacy_paths(env)[1]
    for p in (hook.sync_path(env), legacy_bin):
        paths[p] = ("hook", "owned", None, None, b"", None)
    block = hook.section(env)
    paths[hook.config_path(env)] = ("hook", "edit", hook.strip,
                                    lambda t: hook.add(t, block), b"", None)
    return paths


def _edited(undo, data):
    """A file holds appglass's edit: its undo takes something out."""
    try:
        text = data.decode("utf-8")
        return undo(text) != text
    except Exception:
        return False


def _made(history, p):
    """The oldest ring record of p says it was absent: appglass made it."""
    recs = history.get(p) or []
    return bool(recs) and bool(recs[0].get("absent"))


def _hand_made(history, p, data, planned):
    """A hand path appglass made itself (not adopted): the ring saw it
    absent before appglass first wrote it, and it holds appglass's text (its
    marker, what the family renders there) or a build of its own (planned
    None: the bytes of a build are not known)."""
    return _made(history, p) and (planned is None or data == planned
                                  or bool(MARK.search(data)))


def _edit_is_ours(undo, fn, data, seen):
    """A file holds appglass's edit: its undo takes something out and, with
    no ring record of the path (seen), the edit put back on what is left
    gives the file again (the whole signature: a lone line that looks like
    appglass's is the user's)."""
    if undo is None or not _edited(undo, data):
        return False
    if seen or fn is None:
        return True
    try:
        text = data.decode("utf-8")
        return fn(undo(text)) == text
    except Exception:
        return False


def _edit_marked(undo, data):
    """Every line undo takes out of data says appglass and one carries its
    marker (gtk3's header on the launcher copy it made): appglass's edit,
    even when the fn no longer gives the file again (its source is gone)."""
    try:
        lines = _taken_out(undo, data)
    except Exception:
        return False
    return (bool(lines) and all("appglass" in ln.lower() for ln in lines)
            and any(MARK.search(ln.encode("utf-8")) for ln in lines))


def _taken_out(undo, data):
    """The lines undo takes out of data (the user's edits around them stay)."""
    import collections
    text = data.decode("utf-8")
    left = collections.Counter(undo(text).splitlines())
    out = []
    for ln in text.splitlines():
        if left[ln]:
            left[ln] -= 1
        else:
            out.append(ln)
    return out


def _edit_names_ours(claim, claims):
    """An edited file whose edit the user changed around (the whole-file
    signature no longer holds) is appglass's when its family's own files
    are (claims) and every line its undo takes out says appglass (its name,
    its marker) or names one of those files (gtk4's @import of
    dank-glass.css): its original is then the file with those lines out."""
    owner = claim["owner"]
    names = {os.path.basename(c["path"]) for c in claims
             if c["owner"] == owner and c["kind"] == "owned"}
    if not names:
        return False
    try:
        lines = _taken_out(claim["undo"], claim["data"])
    except Exception:
        return False
    return bool(lines) and all(
        "appglass" in ln.lower() or MARK.search(ln.encode("utf-8"))
        or any(n in ln for n in names) for ln in lines)


def orphans(app):
    """With state.json missing: the files on disk that appglass wrote, the
    ones adopt --rescue would record (lost_claims). [] when state.json is
    there. appglass's own settings.json is not one: the user may have
    written it. A marked file reached through a symlink (or shared with
    another path) is one too: the rescue cannot record it, but it is still
    appglass's, so the refusal and doctor name it until it is cleaned."""
    if not app.state_missing:
        return []
    if app._orphans is None:
        from . import settings as _settings
        sp = _settings.path(app.env)
        claims, _d, _n, linked = _rescue_claims(app, app.backups_at_start)
        app._orphans = sorted({c["path"] for c in claims
                               if c["kind"] != "retired" and c["path"] != sp} | set(linked))
    return app._orphans


def lost_claims(app):
    """adopt --rescue's claims for the state as this run found it: the
    refusal, doctor and the rescue all name these files."""
    return _rescue_claims(app, app.backups_at_start)[0]


def orphan_backups(app):
    """With state.json missing: the originals in backup/ (only a state.json
    names them; a file appglass changed may carry no marker)."""
    return app.backups_at_start if app.state_missing else []


def lost_state_text(app):
    """Why the state counts as lost ("" when it does not)."""
    t = app.env.tilde
    found, origs = orphans(app), orphan_backups(app)
    what = []
    if found:
        what.append("appglass files are on disk: %s" % ", ".join(t(p) for p in found))
    if origs:
        what.append("%s holds the originals of %d file%s appglass changed"
                    % (t(app.backup_dir()), len(origs), "" if len(origs) == 1 else "s"))
    if not what:
        return ""
    what = "; and ".join(what)
    return "state.json is missing (%s) but %s" % (t(app.state.path), what)


def refuse_orphans(app):
    """apply and sync write nothing over appglass files whose record is gone:
    they would be taken for hand-made files, or edited twice."""
    why = lost_state_text(app)
    if why:
        raise AppglassError("%s. Nothing written. %s" % (why, RESCUE_HINT))


def _ring_history(env):
    """{path: [record, ...]} of every ring entry, oldest first: what each
    run found at a path before it first touched it."""
    out = {}
    for n in ring_entries(env):
        m = _load_json(os.path.join(ring_dir(env), n, "manifest.json"))
        files = m.get("files") if isinstance(m, dict) else None
        for p, rec in (files if isinstance(files, dict) else {}).items():
            if isinstance(rec, dict):
                out.setdefault(p, []).append(rec)
    return out


def _bname_paths(app, plan=()):
    """{backup name: path} for every path appglass knows (the ring, the
    state, the restore's plan): which file an original in backup/ is of."""
    st = app.state
    paths = set(plan) | set(_ring_history(app.env))
    for o in st.owners.values():
        paths.update((o.get("files") or {}).keys() if isinstance(o, dict) else ())
    out = {_bname(p): p for p in paths}
    for n, p in (st.data.get("originals") or {}).items():
        if isinstance(p, str):
            out.setdefault(n, p)
    return out


def _bname(p):
    """The name of p's original in backup/ (App.backup)."""
    return hashlib.sha1(p.encode()).hexdigest()[:16] + ".orig"


SET_ASIDE = ".damaged"      # a copy in backup/ the user set aside (untrusted_text)
UNTRUST = {"damaged": "it does not match the ring's record of the original",
           "unchecked": "the ring has no record to check it against"}


def cp_hint(env, bp, p):
    """The hint that puts the original backup/... (bp) of p back by hand."""
    return ("cp %s %s puts it back (it replaces the current file with the copy from "
            "before appglass changed it: changes made to the file since are lost)"
            % (env.tilde(bp), env.tilde(p)))


def untrusted_text(env, bp, p, why):
    """What appglass says of a copy bp of p it cannot trust: never a cp,
    the way out is to set it aside (the state dir keeps it, doctor names
    it) and back the current file up again."""
    t = env.tilde
    return ("%s holds a copy of %s that appglass cannot trust (%s): %s left as it is. "
            "Look at it; mv %s %s%s sets it aside (kept, and the state folder with it, "
            "until you delete it), then apply backs up the current file again"
            % (t(bp), t(p), why, t(p), t(bp), t(bp), SET_ASIDE))


def _kept_text(env, st, n):
    """What backup/n, kept with the state dir, is and the way out of it."""
    bp = os.path.join(env.state_dir, "backup", n)
    if n.endswith(SET_ASIDE):
        return ("%s, a copy set aside as untrusted: delete it once you have looked at it"
                % env.tilde(bp))
    p = (st.data.get("originals") or {}).get(n)
    u = (st.data.get("untrusted") or {}).get(n)
    if not isinstance(p, str) and isinstance(u, dict) and isinstance(u.get("path"), str):
        p = u["path"]
    if not isinstance(p, str):
        return n
    why = _distrust(env, st, n, p, _read(bp) or b"")
    if why is not None:
        return untrusted_text(env, bp, p, why)
    return "%s, the original of %s: %s" % (env.tilde(bp), env.tilde(p), cp_hint(env, bp, p))


def _distrust(env, st, n, p, data):
    """Why backup/n (its bytes: data) is not to be named as p's original in
    a cp hint, or None when it may be: a rescue marked it untrusted (state
    "untrusted"), or the ring's record of the original does not match it,
    or the ring has none and no rescue or restore checked it ("originals")."""
    u = (st.data.get("untrusted") or {}).get(n)
    if isinstance(u, dict):
        return UNTRUST.get(u.get("why"), UNTRUST["unchecked"])
    rec, _good = _ring_original(env, p, n)
    if rec is not None:
        return None if sha(data) == rec["orig_sha256"] else UNTRUST["damaged"]
    if (st.data.get("originals") or {}).get(n) == p:
        return None
    return UNTRUST["unchecked"]


def _holds_keys(keys, data):
    """data (a JSON object) holds a value a merge sets (keys: merge_json's)."""
    try:
        obj = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return False
    return isinstance(obj, dict) and any(
        k in obj and obj[k] == info.get("set") for k, info in (keys or {}).items())


def _only_keys(keys, data):
    """data (a JSON object) holds the values a merge sets and nothing else:
    a file the merge made from nothing (no record, no original, no ring
    needed to tell)."""
    sets = {k: i["set"] for k, i in (keys or {}).items() if "set" in i}
    try:
        obj = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return False
    return bool(sets) and obj == sets


def _named_keys(keys, data):
    """The merge's keys (keys: merge_json's) that data holds at a string
    value naming appglass ("layout": "appglass"): appglass's, whatever
    the file held before. A list or a number may hold the user's too."""
    try:
        obj = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {}
    if not isinstance(obj, dict):
        return {}
    return {k: i for k, i in (keys or {}).items()
            if isinstance(i.get("set"), str) and "appglass" in i["set"].lower()
            and obj.get(k) == i["set"]}


def _through_link(env, p):
    """p is reached through a symlink below the base dir that holds it
    (HOME or an XDG base dir; the base itself may be a link, dotfiles):
    p is another file than its path says, and maybe one appglass reads.
    A path under no base dir counts as one too."""
    bases = sorted({os.path.abspath(x) for x in (env.home, env.config_home, env.data_home,
                                                 env.state_home, env.cache_home)},
                   key=len, reverse=True)
    for base in bases:
        if p.startswith(base + os.sep):
            q = base
            for part in p[len(base) + 1:].split(os.sep):
                q = os.path.join(q, part)
                if os.path.islink(q):
                    return True
            return False
    return True


def _inode(p):
    try:
        st = os.stat(p)
    except OSError:
        return None
    return (st.st_dev, st.st_ino)


def _ring_made(env, p):
    """The ring shows appglass made p and nothing but appglass touched it
    since: the newest record of p says it was absent, and every run after
    it that touched p found it in its state.json as a file appglass created
    (a remove that took it out, then the user's or DMS's own file at the
    same path, breaks the chain)."""
    found = None
    for n in ring_entries(env):
        d = os.path.join(ring_dir(env), n)
        m = _load_json(os.path.join(d, "manifest.json"))
        files = m.get("files") if isinstance(m, dict) else None
        rec = files.get(p) if isinstance(files, dict) else None
        if not isinstance(rec, dict):
            continue
        if rec.get("absent"):
            found = True
            continue
        if not found:
            continue
        st = _load_json(os.path.join(d, "state.json")) if m.get("state") else None
        owners = st.get("owners") if isinstance(st, dict) else None
        if not isinstance(owners, dict) or not any(
                isinstance(o, dict) and isinstance(o.get("files"), dict)
                and (o["files"].get(p) or {}).get("kind") == "created"
                for o in owners.values()):
            found = False
    return bool(found)


def _edit_created(undo, fn, text, made, mark=None):
    """A file appglass edits holds nothing of the user's: empty once
    appglass's lines are out, or (made: the ring shows appglass made it)
    exactly what appglass writes from nothing, or it carries the family's
    CREATED_MARK (a line appglass puts only on a file it makes: gtk3's
    header on a copy of a system launcher). Otherwise the rest is the
    user's (DMS's import, the stock config, a launcher of the user's own),
    and the file is recorded as edited with that rest as the original."""
    try:
        if not undo(text).strip():
            return True
        if mark and any(ln.strip() == mark for ln in text.splitlines()):
            return True
        return bool(made) and fn is not None and fn("") == text
    except Exception:
        return False


def _rescue_claims(app, backups=()):
    """adopt --rescue: ([claim], [doubt], names, linked) for the files appglass wrote,
    edited or adopted. A claim is a dict: path, owner, kind (owned | edit |
    json | retired), data (the bytes now), undo, fn, keys (a merge's),
    backup (its original's name in backup/, when backups holds one), made
    (the ring shows appglass made the file). A doubt is a line for the user:
    a file that looks like appglass's but is left as it is. names: {name in
    backup/: path} of every path appglass may have backed up (the probe's,
    the hand files', the ring's). linked: the paths that look like appglass's
    but are reached through a symlink or shared with another path (never
    claimed; only a hand clean-up takes them out).

    Never claimed: a path reached through a symlinked dir or that is a
    symlink, a file that is also another path appglass writes or a file it
    reads (one inode), a plain copy of a file a family reads (DMS's
    dank-colors.css in a flatpak dir) unless the ring shows appglass made
    it.

    Proof on its own: an original in backup/ (named by sha1 of the path:
    appglass backed the file up, so it adopted or edited it), appglass's
    marker in a file it wrote (a hand path: the stub of an adopted one, the
    hook's own wrapper), its edit in a file it edits (_edit_is_ours,
    _edit_marked), the ring (a hand path or json file it made, a copy it
    made), a json file that holds the merge's keys and nothing else.
    Proof only once the same family has a file proven so (a family applies
    whole or not at all, and the probe plans every family's paths): what
    the family renders there exactly (a unit while the hook is there, a hand
    path), a build of its own, a json key that names appglass, an edit the
    user changed around whose lines all name appglass or the family's
    files."""
    from . import adapters, hook
    from . import settings as _settings
    env = app.env
    t = env.tilde
    have = set(backups)
    history = _ring_history(env)
    hand = {os.path.join(env.home, rel): a for rel, a, _ in adapters.HAND_FILES}
    cand = dict(_engine_ops(app))
    reads = dict(getattr(app, "_probe_reads", {}) or {})
    for p, a in hand.items():
        if p not in cand:
            owner = adopt_owner(app, a, p)
            if owner is not None:
                cand[p] = (owner, "owned", None, None, b"", None)
    for p in history:
        # a json file a family merged into once (the probe plans nothing
        # for one that already holds its keys): the ring names it
        if p not in cand and p.endswith(".json") and _bname(p) in have \
                and not p.startswith(env.state_dir + os.sep):
            cand[p] = (None, "json", None, None, b"", None)
    sp = _settings.path(env)
    cand.setdefault(sp, ("settings", "owned", None, None, b"", None))
    cfg = hook.config_path(env)
    hook_on = (os.path.isfile(cfg) and hook.BEGIN.encode() in (_read(cfg) or b"")) or any(
        os.path.isfile(p) and HOOK_MARK in (_read(p) or b"")
        for p in (hook.sync_path(env), hook.legacy_paths(env)[1]))
    units = {hook.unit_path(env, n) for n in hook.UNITS + tuple(hook.LEGACY_UNITS)}
    # one inode at two paths appglass writes, or at a path it writes and a
    # file it reads: neither path tells whose file it is
    inodes = {}
    for p in cand:
        if os.path.isfile(p) and not _through_link(env, p):
            inodes.setdefault(_inode(p), set()).add(p)
    for p in reads:
        if p not in cand:
            inodes.setdefault(_inode(p), set()).add(p)
    shared = {p for ps in inodes.values() if len(ps) > 1 for p in ps}
    names = {_bname(p): p for p in list(cand) + list(history)}
    read_bytes = {data for p, data in reads.items() if p not in cand and data}
    real = {os.path.realpath(p) for p in list(cand) + list(reads)
            if not (os.path.islink(p) or _through_link(env, p))}
    out, doubts, weak, edits, merged, linked_marked = [], [], [], [], [], []

    def looks(kind, undo, planned, data):
        return (bool(MARK.search(data)) or ADOPTED_MARK in data or HOOK_MARK in data
                or (bool(planned) and data == planned)
                or (kind == "edit" and undo is not None and _edited(undo, data)))
    for p, (owner, kind, undo, fn, planned, keys) in sorted(cand.items()):
        b = _bname(p) if _bname(p) in have else None
        claim = {"path": p, "owner": owner, "kind": kind, "undo": undo, "fn": fn,
                 "keys": keys, "backup": b, "data": None, "made": False,
                 "planned": planned}
        linked = os.path.islink(p) or _through_link(env, p)
        if not os.path.lexists(p):
            if b is not None and (p in hand or p in units) and not linked:
                # an adopted hand file appglass retired (deleted): its
                # original is in backup/
                out.append(dict(claim, kind="retired"))
            continue
        if not os.path.isfile(p):
            continue
        try:
            data = _read(p)
        except OSError:
            continue
        claim["data"] = data
        if linked or p in shared:
            if data and looks(kind, undo, planned, data):
                if looks(kind, undo, None, data) and data not in read_bytes \
                        and os.path.realpath(p) not in real:
                    # appglass's own lines, in no file it writes or reads
                    # at its real path (that one speaks for it)
                    linked_marked.append(p)
                doubts.append("%s %s: left as is (not recorded)" % (
                    t(p), "is reached through a symlink" if linked else
                    "is the same file as another path appglass writes or reads"))
            continue
        if p == sp:
            # appglass's own settings: recorded only when it made the file
            # (one the user wrote stays theirs)
            if _made(history, p):
                out.append(claim)
            else:
                doubts.append("%s is not recorded (nothing says appglass made it; remove "
                              "leaves it)" % t(p))
            continue
        if not data and b is None:
            continue
        made = _ring_made(env, p)
        claim["made"] = made
        if kind == "json":
            if b is not None or _made(history, p) or (owner is not None
                                                     and _only_keys(keys, data)):
                if owner is None:
                    owner = _json_owner(app, p)
                if owner is not None:
                    out.append(dict(claim, owner=owner))
                    continue
            if _holds_keys(keys, data) or MARK.search(data):
                named = _named_keys(keys, data)
                if owner is not None and named:
                    # with the user's keys, no original: the keys that name
                    # appglass, once the family's own files are known (below)
                    merged.append((dict(claim, owner=owner, keys=named),
                                   sorted(set(keys or {}) - set(named))))
                else:
                    doubts.append("%s holds keys appglass merged: left as is (not "
                                  "recorded, no original in backup/; set them back by hand "
                                  "if you want them gone)" % t(p))
            continue
        copy = data in read_bytes
        if p in units:
            kind = "owned"
            # the repo's units say "appGlass:" too: a hand-made copy of one
            # carries it, so the marker proves nothing here
            mine = b is not None or HOOK_MARK in data
            if not mine and hook_on and data == planned:
                weak.append(dict(claim, kind=kind))
        elif p in hand:
            kind = "owned"
            mine = (b is not None or ADOPTED_MARK in data or HOOK_MARK in data
                    or _hand_made(history, p, data, planned))
            if not mine and (planned is None or (bool(planned) and data == planned)):
                weak.append(dict(claim, kind=kind))
            elif not mine and MARK.search(data):
                doubts.append("%s holds appglass's marker but nothing proves appglass "
                              "wrote it: left as is (not recorded)" % t(p))
        elif kind == "edit":
            mine = undo is not None and (_edit_is_ours(undo, fn, data, p in history)
                                         or _edit_marked(undo, data))
            if not mine and undo is not None and _edited(undo, data):
                # the user edited the file around appglass's lines: decided
                # once the family's own files are known (below)
                edits.append(dict(claim, kind=kind))
        elif copy:
            # a plain copy of a file a family reads: only the ring tells
            mine = b is not None or made
            if not mine:
                doubts.append("%s is a copy of a file appglass reads; nothing says appglass "
                              "wrote it: left as is (not recorded; delete it by hand if "
                              "you did not make it)" % t(p))
        else:
            mine = b is not None or bool(MARK.search(data)) or (made and data == planned)
            if not mine and bool(planned) and data == planned:
                weak.append(dict(claim, kind=kind))
        if mine:
            out.append(dict(claim, kind=kind))
    # a family found (a file of it proven) or installed: what it renders
    # there is its own (a family applies whole or not at all)
    # (a build at a hand path needs a proven file: the user's own build may
    # sit there)
    found = {c["owner"] for c in out if c["kind"] in ("owned", "edit")}
    here = set(getattr(app, "_probe_here", ()) or ())
    builds = [c for c in weak if c["path"] in hand and c["planned"] is None]
    for c in [c for c in weak if c not in builds] + builds:
        if c in builds:
            found |= {x["owner"] for x in out if x["kind"] in ("owned", "edit")}
            ok = c["owner"] in found
        else:
            ok = c["owner"] in found or c["owner"] in here
        if ok:
            out.append(c)
        elif c["data"]:
            doubts.append("%s looks like what appglass writes for %s, but %snothing else "
                          "of it is on disk: left as is (not recorded; delete it by hand if "
                          "you did not make it)" % (
                              t(c["path"]), c["owner"],
                              "" if c["owner"] in here else "it is not installed and "))
    owned = {c["owner"] for c in out if c["kind"] == "owned"}
    for c, rest in merged:
        if c["owner"] in owned:
            out.append(c)
            if rest:
                doubts.append("%s: %s may be the user's too: left as is"
                              % (t(c["path"]), ", ".join(rest)))
        else:
            doubts.append("%s holds keys appglass merged: left as is (not recorded, no "
                          "original in backup/; set them back by hand if you want them "
                          "gone)" % t(c["path"]))
    for c in edits:
        if _edit_names_ours(c, out):
            out.append(c)
        else:
            doubts.append("%s holds a line like appglass's but nothing else proves it is: "
                          "left as is (not recorded)" % t(c["path"]))
    out.sort(key=lambda c: c["path"])
    return out, doubts, names, sorted(linked_marked)


def _makes(fn, orig, data):
    """fn (an edit's) turns the original bytes into data."""
    try:
        return fn(orig.decode("utf-8")) == data.decode("utf-8")
    except Exception:
        return False


def _ring_original(env, p, name, skip=None):
    """What the ring says of backup/name, the original of p: (record,
    bytes). record: {"orig_sha256": the bytes the backup must hold, and
    "sha256" when a state.json says what appglass wrote}, from the newest
    ring entry that tells: the run that made the backup (the entry saw
    backup/name absent and holds p as that run found it: a first apply, an
    adopt), else the newest entry with a readable state.json, when its
    record of p names that backup (an older state may name an older
    backup). None when the ring cannot tell. bytes: a ring blob with that
    sha256 (else None). skip: an entry not to read (the rescue's own)."""
    bp = os.path.join(env.state_dir, "backup", name)
    rec = None
    for n in reversed(ring_entries(env)):
        if n == skip:
            continue
        d = os.path.join(ring_dir(env), n)
        m = _load_json(os.path.join(d, "manifest.json"))
        if not isinstance(m, dict):
            continue
        files = m.get("files") if isinstance(m.get("files"), dict) else {}
        made, at = files.get(bp), files.get(p)
        if isinstance(made, dict) and made.get("absent") and isinstance(at, dict) \
                and isinstance(at.get("sha256"), str):
            rec = {"orig_sha256": at["sha256"]}
            break
        if not m.get("state"):
            continue
        st = _load_json(os.path.join(d, "state.json"))
        owners = st.get("owners") if isinstance(st, dict) else None
        if not isinstance(owners, dict):
            continue        # an unreadable state.json a rescue kept: no state
        for o in owners.values():
            r = ((o.get("files") if isinstance(o, dict) else None) or {}).get(p)
            if isinstance(r, dict) and isinstance(r.get("backup"), str) \
                    and os.path.basename(r["backup"]) == name \
                    and isinstance(r.get("orig_sha256"), str):
                rec = r
        break           # only the newest state: an older one may name an older backup
    if rec is None:
        return None, None
    for n in ring_entries(env):
        d = os.path.join(ring_dir(env), n)
        m = _load_json(os.path.join(d, "manifest.json"))
        files = m.get("files") if isinstance(m, dict) else None
        for r in (files.values() if isinstance(files, dict) else ()):
            if isinstance(r, dict) and r.get("sha256") == rec["orig_sha256"] \
                    and isinstance(r.get("blob"), str):
                data = _read(os.path.join(d, r["blob"]))
                if data is not None and sha(data) == rec["orig_sha256"]:
                    return rec, data
    return rec, None


def _json_owner(app, p):
    """The family whose files sit next to the json file p (the ring names
    it, the probe does not): the owner of a planned path in the same tree."""
    best, owner = 0, None
    for q, (o, *_rest) in _engine_ops(app).items():
        if o in app.families:
            n = len(os.path.commonpath([os.path.dirname(p), os.path.dirname(q)]))
            if n > best:
                best, owner = n, o
    home = len(app.env.home)
    return owner if best > home else None


def _rescue_dirs(app, records, history):
    """The dirs appglass made for the files it created (records): the ones
    the ring saw missing before the run that made the file (its newest
    record of the file absent), and only those when the ring has a record of
    the file. With no ring record, a best guess (docs/README.md, Lost
    state.json): the parents that hold nothing but such files (up to a base
    dir), so an empty dir of the app's own that appglass wrote into is
    counted; ~/.local/bin never is."""
    env = app.env
    created = {p for p, r in records.items() if r.get("kind") == "created"}
    out = set()
    for p in created:
        made = [r for r in history.get(p) or [] if r.get("absent")]
        for d in (made[-1].get("dirs") or []) if made else []:
            if os.path.isdir(d):
                out.add(d)
    bases = {os.path.abspath(x) for x in (env.home, env.config_home, env.data_home,
                                          env.state_home, env.cache_home)}
    bases |= {os.path.dirname(x) for x in bases if x.startswith(env.home + os.sep)}
    bases.add(os.path.join(env.home, ".local", "bin"))

    def only_ours(d):
        try:
            names = os.listdir(d)
        except OSError:
            return False
        for n in names:
            q = os.path.join(d, n)
            if os.path.islink(q):
                return False
            if os.path.isdir(q):
                if q not in out:
                    return False
            elif q not in created:
                return False
        return True
    # climb inside HOME or inside an XDG base dir (they may be outside HOME),
    # never up to or past one
    roots = [b for b in bases | {env.home} if b != "/"]

    def inside(d):
        return any(d.startswith(b + os.sep) for b in roots)
    for p in sorted(created, key=len, reverse=True):
        if history.get(p):
            continue        # the ring knows which dirs were there
        d = os.path.dirname(p)
        while inside(d) and d not in bases and only_ours(d):
            out.add(d)
            d = os.path.dirname(d)
    return sorted(out)


def cmd_rescue(app, dry_run=False):
    """adopt --rescue: state.json lost (missing or unreadable) with no
    saved one to restore. Every appglass file on disk and every original in
    backup/ goes into a new ring entry first (the unreadable state.json
    too); then state.json is made again: the files appglass wrote are
    recorded as its own (remove deletes them), the hand files it adopted
    (their original in backup/) as adopted (remove gives the original
    back, a retired one too), a json file it merged into with its original
    from backup/, the files it edited with the original that is the file
    without appglass's lines."""
    app.no_event("rescue a lost state")
    env = app.env
    t = env.tilde
    lost = app.state_unreadable or (app.state_missing and bool(
        orphans(app) or orphan_backups(app)))
    if not lost:
        raise AppglassError("adopt --rescue: %s is %s: nothing to rescue (appglass doctor "
                            "lists the drift)" % (t(app.state.path), "there and readable"
                                                  if not app.state_missing else
                                                  "missing, with no appglass file on disk"))
    bdir = app.backup_dir()
    try:
        backups = sorted(os.listdir(bdir))
    except OSError:
        backups = []
    history = _ring_history(env)
    claims, doubts, names, linked = _rescue_claims(app, backups)
    for d in doubts:
        app.warn("adopt --rescue: %s" % d)
    from . import settings as _settings
    if linked and not backups and not app.state_unreadable and all(
            c["path"] == _settings.path(env) for c in claims):
        # only files no record can prove: a state.json naming nothing would
        # hide them, and apply would write over them as if they were yours
        raise AppglassError(
            "adopt --rescue: nothing to record: %s %s like appglass's but reached through a "
            "symlink or shared with another path, so nothing proves it; take appglass's "
            "lines out of %s (or delete %s) by hand, then apply and remove run again "
            "(nothing written)" % (", ".join(t(p) for p in linked),
                                   "looks" if len(linked) == 1 else "look",
                                   "it" if len(linked) == 1 else "them",
                                   "it" if len(linked) == 1 else "them"))

    def what(c):
        if c["kind"] == "edit" and c.get("from_backup"):
            return "edited: remove puts the original back"
        if c["kind"] == "edit":
            return "edited: its original is the file without appglass's lines"
        if c["kind"] == "retired":
            return "adopted and retired: remove puts the original back"
        if c["backup"]:
            return ("merged into: remove puts the original back" if c["kind"] == "json"
                    else "adopted: remove puts the original back")
        if c["kind"] == "json":
            return "merged into: remove takes appglass's keys out"
        return "written by appglass"
    if dry_run:
        for c in claims:
            app.info("adopt --rescue: would record %s (%s, %s)" % (t(c["path"]), c["owner"],
                                                                  what(c)))
        app.info("adopt --rescue: would save them and %d original%s of backup/ in a new "
                 "ring entry first" % (len(backups), "" if len(backups) == 1 else "s"))
        return
    # 1. everything into one new ring entry, before a byte changes
    app._ring_entry()
    for c in claims:
        app.snapshot(c["path"])
    for n in backups:
        app.snapshot(os.path.join(bdir, n))
    entry = os.path.basename(app.ring_entry)
    # 2. state.json made again
    st = app.state
    st.unreadable = False
    st.save_guard = None
    st.data = {"version": STATE_VERSION, "owners": {}, "state_parents": []}
    app.lost_state = app.state_missing = app.state_unreadable = False
    app._orphans, app.backups_at_start = None, []
    used = set()
    untrusted = {}      # {name: {"path", "why"}}: an original the ring does not vouch for
    records = {}

    def orig_mode(p, orig):
        # the mode the original had: the ring's oldest record of those bytes
        for rec in history.get(p) or []:
            if rec.get("sha256") == sha(orig) and isinstance(rec.get("mode"), int):
                return rec["mode"]
        return _mode(p) if os.path.isfile(p) else None
    for c in claims:
        p, owner, kind, data, b = c["path"], c["owner"], c["kind"], c["data"], c["backup"]
        orig = _read(os.path.join(bdir, b)) if b else None
        ring_rec = None
        if b and orig is not None:
            # the original is checked against the ring (the run that made
            # it, or the last state.json): a damaged one is never put back
            ring_rec, good = _ring_original(env, p, b, skip=entry)
            bp = os.path.join(bdir, b)
            if ring_rec is not None and sha(orig) != ring_rec["orig_sha256"]:
                if good is None and kind == "edit":
                    # its original is the file without appglass's lines (the
                    # undo below), as with no backup at all
                    app.warn("adopt --rescue: %s, the original of %s, does not match the one "
                             "recorded for it (sha256) and the ring holds no copy: the "
                             "original is made again from the file without appglass's lines "
                             "(the damaged copy stays in the ring entry %s until remove "
                             "deletes the ring)" % (t(bp), t(p), entry))
                    orig, ring_rec = None, None
                elif good is None:
                    app.warn("adopt --rescue: %s"
                             % untrusted_text(env, bp, p, UNTRUST["damaged"]))
                    untrusted[b] = {"path": p, "why": "damaged"}
                    continue
            if ring_rec is not None and orig is not None and sha(orig) != ring_rec["orig_sha256"]:
                app.warn("adopt --rescue: %s, the original of %s, does not match the one "
                         "recorded for it (sha256): the ring's copy put in its place"
                         % (t(bp), t(p)))
                env.guard(bp)
                _write_durable(bp, good)
                orig = good
            if ring_rec is None and orig != data and kind != "edit":
                # nothing to check it against: never put back unchecked
                app.warn("adopt --rescue: %s"
                         % untrusted_text(env, bp, p, UNTRUST["unchecked"]))
                untrusted[b] = {"path": p, "why": "unchecked"}
                continue
        o = st.owners.setdefault(owner, {"files": {}, "dirs": []})
        if kind == "retired":
            rec = {"kind": "modified", "how": "owned", "sha256": None, "adopted": True,
                   "retired": True, "backup": os.path.join("backup", b),
                   "orig_sha256": sha(orig), "orig_mode": orig_mode(p, orig)}
            used.add(b)
        elif kind == "owned":
            rec = {"kind": "created", "how": "owned", "sha256": sha(data)}
            if b:
                # an adopted hand file: its original is still in backup/
                rec = {"kind": "modified", "how": "owned", "sha256": sha(data),
                       "adopted": True, "backup": os.path.join("backup", b),
                       "orig_sha256": sha(orig), "orig_mode": orig_mode(p, orig)}
                used.add(b)
            elif ADOPTED_MARK in data:
                app.warn("adopt --rescue: %s: the hand file appglass adopted is not in "
                         "backup/ any more; remove deletes the stub (a copy stays in the "
                         "ring entry %s until remove deletes the ring)" % (t(p), entry))
        elif kind == "json":
            try:
                cur = json.loads(data.decode("utf-8"))
                base = json.loads(orig.decode("utf-8")) if orig and orig.strip() else {}
            except (ValueError, UnicodeDecodeError):
                cur = base = None
            if not isinstance(cur, dict) or not isinstance(base, dict):
                app.warn("adopt --rescue: %s is not a JSON object now or in backup/: left "
                         "as is (not recorded)" % t(p))
                continue
            sets = {k: i["set"] for k, i in (c["keys"] or {}).items() if "set" in i}
            if not sets:
                # the probe plans nothing (the file holds the keys): the keys
                # that differ from the original are appglass's
                sets = {k: v for k, v in cur.items() if k not in base or base[k] != v}
            keys = {k: {"present": k in base, "value": base.get(k), "set": v}
                    for k, v in sets.items()}
            # app_rewrote: remove puts only these keys back (and the
            # original's bytes when nothing else changed)
            rec = {"kind": "created", "how": "json", "sha256": sha(data), "keys": keys,
                   "app_rewrote": True}
            if b:
                rec.update(kind="modified", backup=os.path.join("backup", b),
                           orig_sha256=sha(orig))
                used.add(b)
            if keys:
                app.warn("adopt --rescue: %s: recorded %s as appglass's keys"
                         % (t(p), ", ".join(sorted(keys))))
        elif b and orig is not None and c["fn"] is not None and _makes(c["fn"], orig, data) \
                and ring_rec is not None and ring_rec.get("sha256") in (None, sha(data)):
            # the file still holds what appglass makes of the original in
            # backup/: that original goes back byte for byte (its layout too)
            rec = {"kind": "modified", "how": "edit", "sha256": sha(data),
                   "backup": os.path.join("backup", b), "orig_sha256": sha(orig)}
            used.add(b)
            c["from_backup"] = True
        else:
            text = c["undo"](data.decode("utf-8"))
            orig = text.encode("utf-8")
            fam = app.families.get(c["owner"])
            if _edit_created(c["undo"], c["fn"], data.decode("utf-8"), c["made"],
                             getattr(fam, "CREATED_MARK", None)):
                # nothing of the user's in it: appglass made it from empty
                rec = {"kind": "created", "how": "edit", "sha256": sha(data)}
                if orig.strip():
                    rec["pristine_sha256"] = sha(orig.strip())
            else:
                if c["fn"] is not None and not c["made"]:
                    try:
                        maybe = c["fn"]("") == data.decode("utf-8")
                    except Exception:
                        maybe = False
                    if maybe:
                        app.warn("adopt --rescue: %s holds what appglass writes from nothing, "
                                 "but nothing says appglass made it: recorded as edited, so "
                                 "remove leaves what is not appglass's in it (delete it by "
                                 "hand if you did not have it before)" % t(p))
                b = _bname(p)
                path = os.path.join(bdir, b)
                env.guard(path)
                os.makedirs(bdir, exist_ok=True)
                _write_durable(path, orig)
                rec = {"kind": "modified", "how": "edit", "sha256": sha(data),
                       "backup": os.path.join("backup", b), "orig_sha256": sha(orig)}
                used.add(b)
        if rec.get("orig_mode") is None:
            rec.pop("orig_mode", None)
        o["files"][p] = rec
        records[p] = rec
        app.info("adopt --rescue: recorded %s (%s, %s)" % (t(p), owner, what(c)))
    # the dirs appglass made, so remove takes them out again
    for d in _rescue_dirs(app, records, history):
        heirs = [n for n, o in st.owners.items()
                 if any(p.startswith(d + os.sep) for p in o.get("files", {}))]
        if heirs:
            st.owners[heirs[0]].setdefault("dirs", []).append(d)
    if "hook" in st.owners and any(r.get("adopted") for r in st.owners["hook"]["files"].values()):
        # hand-made units: hook remove keeps the ones enabled now enabled
        from . import hook
        sd = hook.record_enabled(app, {})
        if sd:
            st.owners["hook"]["systemd"] = sd
    # 3. originals no record names stay in backup/: they may be the only
    # copy of a file the rescue left as it is (a path reached through a
    # link); the state dir stays with them (State.destroy) until each one
    # is back in place
    left = [n for n in backups if n not in used]
    kept = {}
    for n in left:
        bp = os.path.join(bdir, n)
        p = names.get(n)
        if n in untrusted:
            continue        # said above
        if n.endswith(SET_ASIDE):
            app.warn("adopt --rescue: %s is a copy set aside as untrusted: kept there, and "
                     "the state folder with it, until you delete it" % t(bp))
        elif p is not None:
            ring_rec, good = _ring_original(env, p, n, skip=entry)
            if ring_rec is None or (good is None and sha(_read(bp) or b"")
                                    != ring_rec["orig_sha256"]):
                why = "unchecked" if ring_rec is None else "damaged"
                untrusted[n] = {"path": p, "why": why}
                app.warn("adopt --rescue: %s"
                         % untrusted_text(env, bp, p, UNTRUST[why]))
                continue
            if sha(_read(bp) or b"") != ring_rec["orig_sha256"]:
                env.guard(bp)
                _write_durable(bp, good)
                app.warn("adopt --rescue: %s, the original of %s, does not match the one "
                         "recorded for it (sha256): the ring's copy put in its place"
                         % (t(bp), t(p)))
            kept[n] = p
            app.warn("adopt --rescue: %s holds the original of %s, which is not recorded: "
                     "kept there, and the state folder with it (a full remove too), until "
                     "that file holds it again (%s)" % (t(bp), t(p), cp_hint(env, bp, p)))
        else:
            app.warn("adopt --rescue: %s holds an original no file appglass knows names: "
                     "kept there, and the state folder with it (appglass restore --list "
                     "shows the ring)" % t(bp))
    if kept:
        st.data["originals"] = kept
    if untrusted:
        # never named in a cp hint; doctor names them until set aside
        st.data["untrusted"] = untrusted
    marked = {p: sha(_read(p)) for p in linked if p not in kept.values() and os.path.isfile(p)}
    if marked:
        # appglass's lines in a file it cannot record: doctor names it until
        # the user changes it
        st.data["linked"] = marked
    st.save()
    app.info("adopt --rescue: %d file%s recorded; the files as they were are in the ring "
             "entry %s until remove deletes the ring (appglass restore %s puts them back "
             "before that); appglass apply runs again, "
             "appglass remove takes appglass's parts out"
             % (len(records), "" if len(records) == 1 else "s", entry, entry))


def cmd_restore(app, ident=None, list_only=False):
    """Put a ring entry back: its files (bytes and mode, or absent) and its
    state.json. The state before the restore becomes a new entry."""
    env = app.env
    names = ring_entries(env)
    if list_only:
        if not names:
            app.info("restore: the ring is empty (%s)" % env.tilde(ring_dir(env)))
        for n in reversed(names):
            with open(os.path.join(ring_dir(env), n, "manifest.json")) as f:
                m = json.load(f)
            files = m.get("files", {})
            app.info("%s  %d file%s%s" % (n, len(files), "" if len(files) == 1 else "s",
                                         ", state.json" if m.get("state") else ""))
        return
    app.no_event("restore a ring entry")
    if not names:
        raise AppglassError("restore: the ring is empty (%s): nothing saved to put back"
                            % env.tilde(ring_dir(env)))
    ident = ident or names[-1]
    if ident not in names:
        raise AppglassError("restore: no ring entry %s (appglass restore --list shows them)"
                            % ident)
    # an older entry: every newer one is undone too, newest first. Each
    # entry holds the files as they were before its run first touched them,
    # so the oldest entry naming a path has its bytes before `ident`
    chain = names[names.index(ident):]
    plan = {}
    for n in reversed(chain):
        d = os.path.join(ring_dir(env), n)
        with open(os.path.join(d, "manifest.json")) as f:
            for p, rec in json.load(f).get("files", {}).items():
                plan[p] = (n, d, rec)
    src = os.path.join(ring_dir(env), ident)
    with open(os.path.join(src, "manifest.json")) as f:
        m = json.load(f)
    # every blob read and checked before the first file changes
    from .families import herdr     # an absolute HERDR_APP_HOME is written as is
    bases = {os.path.abspath(x) for x in (env.home, env.config_home, env.data_home,
                                          env.state_home, env.cache_home,
                                          herdr.app_home(env))}
    blobs = {}
    for p, (n, d, rec) in plan.items():
        # appglass writes only under these: a manifest naming any other
        # path was not written by it (no restore as root reaches /etc)
        if not (os.path.isabs(p) and any(
                os.path.abspath(p).startswith(b + os.sep) for b in bases)):
            raise AppglassError("restore: ring entry %s names %s, outside the home folder, "
                                "the XDG dirs and HERDR_APP_HOME: nothing restored" % (n, p))
        env.guard(p)
        if rec.get("blob"):
            with open(os.path.join(d, rec["blob"]), "rb") as f:
                data = f.read()
            if sha(data) != rec.get("sha256"):
                raise AppglassError("restore: %s in %s is damaged" % (rec["blob"], n))
            blobs[p] = data
    app.ring_keep = ident
    bdir = app.backup_dir()
    held = []       # originals in backup/ the restore would take out
    for p, (n, d, rec) in sorted(plan.items()):
        if rec.get("absent") and os.path.dirname(p) == bdir and os.path.isfile(p):
            held.append(os.path.basename(p))
            continue    # below, once the files are back
        if os.path.islink(p) and "link" not in rec:
            # a link now where the entry saw a plain file (or none): yours
            # (to a dotfiles folder), put there since; appglass makes none
            app.warn("%s is a link now (it was not when the ring entry was taken); "
                     "left as is" % env.tilde(p))
            continue
        app.snapshot(p)
        if rec.get("absent"):
            if os.path.lexists(p):
                os.remove(p)
        elif "link" in rec:
            if not (os.path.islink(p) and os.readlink(p) == rec["link"]):
                if os.path.lexists(p):
                    os.remove(p)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                os.symlink(rec["link"], p)
            if p in blobs:
                # the bytes behind the link, written through it
                env.guard(p)
                os.makedirs(os.path.dirname(os.path.realpath(p)), exist_ok=True)
                _inplace_write(p, blobs[p])
                if rec.get("mode") is not None:
                    os.chmod(p, rec["mode"])
        else:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            _atomic_write(p, blobs[p])
            if rec.get("mode") is not None:
                os.chmod(p, rec["mode"])
        app._note(p)
    gone = set()
    for n, d, rec in plan.values():
        gone.update(rec.get("dirs", ()) if rec.get("absent") else ())
    for d in sorted(gone, key=len, reverse=True):
        try:
            env.guard(d)
            os.rmdir(d)         # the dirs the undone runs made, when empty
        except OSError:
            pass
    app._ring_entry()           # the state before the restore, even with no file
    st = app.state.path
    env.guard(st)
    saved = os.path.join(src, "state.json")
    has_state = bool(m.get("state") and os.path.isfile(saved))
    if not has_state and os.path.isdir(bdir):
        # before appglass had a state: every original in backup/ goes
        held = sorted(set(held) | set(os.listdir(bdir)))
    # an original goes only once its file holds it again: one the entry
    # did not put back (a ring record of a link with no bytes, an entry
    # without that file) stays, the only copy
    where = _bname_paths(app, plan)
    kept = {}
    for n in sorted(held):
        bp = os.path.join(bdir, n)
        env.guard(bp)
        b = _read(bp)
        q = where.get(n)
        if b is not None and not (q and os.path.isfile(q) and _read(q) == b):
            kept[n] = q
            continue
        app.snapshot(bp)
        os.remove(bp)
    if os.path.isdir(bdir) and not os.listdir(bdir):
        os.rmdir(bdir)
    if has_state:
        with open(saved, "rb") as f:
            _atomic_write(st, f.read())
    elif os.path.lexists(st):
        os.remove(st)
    t = env.tilde
    untrusted = {}
    for n, q in sorted(kept.items()):
        bp = os.path.join(bdir, n)
        why = _distrust(env, app.state, n, q, _read(bp) or b"") if q else None
        if why is not None:
            # the state before the restore, or the ring, does not vouch for it
            untrusted[n] = {"path": q, "why": "damaged" if why == UNTRUST["damaged"]
                            else "unchecked"}
            app.warn("restore: %s" % untrusted_text(env, bp, q, why))
            continue
        app.warn("restore: %s holds the original of %s, which this entry did not put back: "
                 "kept there, and the state folder with it, until that file holds it again%s"
                 % (t(bp), t(q) if q else "a file the ring does not name",
                    " (%s)" % cp_hint(env, bp, q) if q else
                    " (appglass restore --list shows the ring)"))
    app.state = State(env)
    app.state.event_guard = app.no_event
    if not os.path.lexists(st):
        # an empty state when nothing of appglass is left on disk: remove and
        # glass off run again (with appglass files left, the refusal stays)
        app.state_missing, app._orphans, app.backups_at_start = True, None, []
        if not lost_state_text(app):
            try:
                parents = json.loads(app._state_bytes.decode("utf-8"))["state_parents"]
            except (AttributeError, ValueError, KeyError, TypeError):
                parents = []
            app.state.data["state_parents"] = list(parents or [])
            app.state.save()
    if kept and os.path.lexists(st):
        named = {k: v for k, v in kept.items() if v and k not in untrusted}
        if named:
            app.state.data["originals"] = dict(app.state.data.get("originals") or {}, **named)
        if untrusted:
            app.state.data["untrusted"] = dict(app.state.data.get("untrusted") or {},
                                               **untrusted)
        if named or untrusted:
            app.state.save()
    app.keep_state_dir = True
    app.info("restore: %s put back (%d file%s%s%s); the state before it is %s"
             % (ident, len(plan), "" if len(plan) == 1 else "s",
                ", state.json" if m.get("state") else ", no state.json",
                ", with the %d newer entr%s undone" % (len(chain) - 1, "y" if len(chain) == 2
                                                       else "ies") if len(chain) > 1 else "",
                os.path.basename(app.ring_entry)))


def _quiet(app, fn, *a, **kw):
    q = app.quiet
    app.quiet = True
    try:
        return fn(*a, **kw)
    finally:
        app.quiet = q


def _aside_name(env, p):
    """The first free <file>.appglass-changed, .appglass-changed.1, .2 ..:
    a version saved aside earlier is never written over."""
    keep = p + ".appglass-changed"
    n = 0
    while os.path.lexists(keep if n == 0 else "%s.%d" % (keep, n)):
        n += 1
    keep = keep if n == 0 else "%s.%d" % (keep, n)
    env.guard(keep)
    return keep


def _saved_aside(p, data):
    """The newest <file>.appglass-changed[.N] holds data already."""
    keep, n, last = p + ".appglass-changed", 0, None
    while os.path.lexists(keep if n == 0 else "%s.%d" % (keep, n)):
        last = keep if n == 0 else "%s.%d" % (keep, n)
        n += 1
    try:
        return last is not None and not os.path.islink(last) and _read(last) == data
    except OSError:
        return False


def _save_aside(app, paths):
    """doctor --fix re-renders files appglass owns: a hand version is saved
    as <file>.appglass-changed (or the first free .appglass-changed.N) first."""
    for p in paths:
        if not os.path.isfile(p) or os.path.islink(p) or _saved_aside(p, _read(p)):
            continue
        keep = _aside_name(app.env, p)
        _write_durable(keep, _read(p))
        app.warn("%s re-rendered; your version saved as %s"
                 % (app.env.tilde(p), app.env.tilde(keep)))


def doctor_drift(app):
    """The drift between the repo render and the disk: [(line, fix)], fix a
    function that repairs it, or None when only the user can."""
    from . import hook, niri, plugin
    env, st = app.env, app.state
    out = []
    tilde = env.tilde
    problem = state_link_problem(env)
    if problem:
        out.append((problem, None))
        return out
    if app.state_unreadable:
        out.append(("state.json is unreadable (%s): %s" % (tilde(st.path), UNREADABLE_HINT),
                    None))
        return out
    if lost_state_text(app):
        out.append(("%s: %s" % (lost_state_text(app), RESCUE_HINT), None))
        return out
    # the hook: its units, scripts and matugen section
    if hook.installed(app):
        try:
            ctx = hook.plan(app, keep_optout=True)
            changed = app.commit(ctx, dry_run=True)
        except Conflict as ex:
            changed, ctx = [], None
            out.append(("hook: %s" % ex, None))
        owned = [p for p in changed if ctx is not None and ctx.ops[p].kind == "owned"]
        cfg = hook.config_path(env)
        rec = st.owners["hook"].get("files", {}).get(cfg) or {}
        if cfg in changed and os.path.isfile(cfg) and not hook.opted_out(app) \
                and sha(_read(cfg)) != rec.get("sha256"):
            # the section changed since hook install (an edit inside it, a
            # flag added to post_hook): re-rendered, the user's text saved
            # aside first, like a unit
            owned.append(cfg)
        if hook.opted_out(app):
            # the user took the section out: matugen no longer re-applies;
            # theirs to decide, like the niri include (spec 1.10)
            out.append(("hook: %s no longer holds the appglass hook section: a theme "
                        "change no longer re-applies the glass (appglass hook install "
                        "puts it back)" % tilde(hook.config_path(env)), None))

        def fix_hook():
            _save_aside(app, owned)
            hook.install(app, keep_optout=True)
        for p in changed:
            what = "is missing" if not os.path.lexists(p) else "differs from the repo render"
            out.append(("hook: %s %s" % (tilde(p), what), ("hook", fix_hook)))
        tool = hook.systemctl(env)
        if tool:
            for _, unit, _ in hook.ENABLED:
                r = hook._ctl(app, "is-failed", "--quiet", unit)
                if r is not None and r.returncode == 0:
                    out.append(("hook: %s has failed (systemctl --user status %s)" % (unit, unit),
                                ("ctl:" + unit, lambda u=unit: (hook._ctl(app, "reset-failed", u),
                                                                hook._ctl(app, "restart", u)))))
    else:
        for n in hook.UNITS:
            p = hook.unit_path(env, n)
            if os.path.isfile(p) and st.owner_of(p) is None \
                    and _read(p) != hook.unit_render(env, n):
                out.append(("hook: %s is hand-made and differs from the repo render "
                            "(appglass adopt %s takes it over and installs the hook)"
                            % (tilde(p), tilde(p)), None))
    # the niri rule and include
    if "niri" in st.owners:
        frag = os.path.join(os.path.dirname(niri.config_path(env)), niri.FILE)

        def fix_niri():
            _save_aside(app, [frag])
            niri.sync(app)
        for p in _quiet(app, niri.sync, app, dry_run=True):
            what = "is missing" if not os.path.lexists(p) else "differs from the render"
            out.append(("niri: %s %s" % (tilde(p), what), ("niri", fix_niri)))
        cfg = niri.config_path(env)
        text = _read(cfg) if os.path.isfile(cfg) else None
        if text is not None and not niri._HAS_INCLUDE.search(text.decode("utf-8", "replace")):
            # taken out by hand: an opt-out apply keeps (spec 1.10)
            out.append(("niri: %s no longer includes %s: the glass apps stay under the "
                        "global niri opacity (appglass remove, then apply, puts it back)"
                        % (tilde(cfg), niri.FILE), None))
    # every other owned file against its recorded sha256
    for name in sorted(st.owners):
        if name in ("hook", "niri", "settings"):
            continue
        drift = []
        for p, rec in sorted(st.owners[name].get("files", {}).items()):
            if rec.get("cut") and os.path.isfile(p):
                # (State.settle: neither its old bytes nor its new ones)
                drift.append((p, "was cut half way by a stopped run (appglass remove gives "
                                 "the original back, apply writes it again)"))
                continue
            if rec.get("how") != "owned" or rec.get("retired") or rec.get("unplanned") \
                    or app._link_of_yours(rec, p):
                # (unplanned: an event run found its target gone, a vault on
                # a drive not mounted; kept for remove, not re-rendered)
                continue
            cur = _read(p) if os.path.isfile(p) else None
            if cur is not None and sha(cur) == rec.get("sha256"):
                continue
            drift.append((p, "is missing" if cur is None else "changed since apply"))
        fix = (("apply:" + name, lambda n=name, ps=[p for p, _ in drift]:
                (_save_aside(app, ps), cmd_apply(app, only=n)))
               if name in app.families else None)
        out.extend(("%s: %s %s" % (name, tilde(p), what), fix) for p, what in drift)
    # the originals remove puts back
    for name in sorted(st.owners):
        for p, rec in sorted(st.owners[name].get("files", {}).items()):
            b = rec.get("backup")
            if b and os.path.isfile(os.path.join(env.state_dir, b)):
                bb = _read(os.path.join(env.state_dir, b))
                if rec.get("orig_sha256") and sha(bb) != rec["orig_sha256"]:
                    out.append(("%s: %s: its original %s does not match the original "
                                "recorded (sha256): remove refuses to put it back "
                                "(appglass restore --list shows the ring)"
                                % (name, tilde(p), tilde(os.path.join(env.state_dir, b))),
                                None))
                continue
            if not b:
                continue
            cur = _read(p) if os.path.isfile(p) else None
            if cur is not None and sha(cur) == rec.get("orig_sha256"):
                why = ("is back to its original but still recorded (a remove that "
                       "stopped half way; appglass remove finishes it)")
            else:
                why = ("has no original in %s: remove cannot put it back (appglass "
                       "restore --list shows the ring)" % tilde(app.backup_dir()))
            out.append(("%s: %s %s" % (name, tilde(p), why), None))
    # what a rescue left for the user: an original it could not record, a
    # marked file behind a link (only a hand action takes them out)
    origs = dict((st.data.get("untrusted") or {}), **(st.data.get("originals") or {}))
    for n in sorted(st.unnamed_backups()):
        bp = os.path.join(app.backup_dir(), n)
        if n in origs or n.endswith(SET_ASIDE):
            if not st.back_in_place(n):
                out.append((_kept_text(env, st, n) + (
                    "" if n.endswith(SET_ASIDE) else
                    " (not recorded: remove cannot put it back)"), None))
        else:
            # a run stopped after it backed a file up, before it recorded it
            out.append(("%s holds an original no record names (a run stopped half way): "
                        "remove keeps the state folder for it (appglass restore --list "
                        "shows the ring)" % tilde(bp), None))
    for p, h in sorted((st.data.get("linked") or {}).items()):
        if os.path.isfile(p) and sha(_read(p)) == h:
            out.append(("%s still holds appglass's lines but is reached through a symlink "
                        "(not recorded): take them out by hand" % tilde(p), None))
    # the plugin link
    dst = plugin.target(env)
    if os.path.islink(dst) and not os.path.exists(dst):
        def relink():
            env.guard(dst)
            app.snapshot(dst)
            os.remove(dst)
            plugin.install(app)
        out.append(("plugin: %s is a dangling link (to %s)" % (tilde(dst), os.readlink(dst)),
                    ("plugin", relink)))
    elif os.path.islink(dst) and not plugin._ours(dst):
        out.append(("plugin: %s links to %s, not to %s (move it away, then appglass plugin "
                    "install)" % (tilde(dst), os.readlink(dst), plugin.source()), None))
    elif os.path.lexists(dst) and not os.path.islink(dst):
        out.append(("plugin: %s is a folder, not a link to %s: a copy does not follow the "
                    "repository (move it away, then appglass plugin install)"
                    % (tilde(dst), plugin.source()), None))
    return out


def cmd_doctor(app, fix=False):
    """Lists the drift, one line each; --fix repairs what is the engine's
    own (the ring keeps what it overwrites). 0 clean, 1 drift left. A family
    that renders on the GPU or the CPU says which first (not drift)."""
    if not app.state_unreadable and not lost_state_text(app):
        for name in sorted(app.state.owners):
            rd = family_render(app, name)
            if rd:
                where = "plain, without glass" if rd[0] == "off" else "on the " + rd[0].upper()
                print("render: %s %s%s" % (name, where, " (%s)" % rd[1] if rd[1] else ""),
                      file=app.out)
    drift = doctor_drift(app)
    if not drift:
        app.info("doctor: no drift")
        return 0
    for line, f in drift:
        print("drift: %s%s" % (line, "" if f or not fix else " (not fixed: yours to decide)"),
              file=app.out)
    if not fix:
        print("doctor: %d drift%s (appglass doctor --fix repairs the ones appglass owns)"
              % (len(drift), "" if len(drift) == 1 else "s"), file=app.out)
        return 1
    done = set()
    for line, f in drift:
        if f and f[0] not in done:
            done.add(f[0])
            f[1]()
    left = doctor_drift(app)
    if left:
        for line, _ in left:
            print("still: %s" % line, file=app.out)
        return 1
    print("doctor: fixed, no drift left", file=app.out)
    return 0


def detected(app):
    """detect records with the learned cache and the open windows merged in."""
    from . import engine, learn
    # (a reset of the memo, _engine_records None, drops this scan too)
    recs = getattr(app, "_engine_scan", None)
    if recs is not None and getattr(app, "_engine_records", None) is not None:
        recs = json.loads(json.dumps(recs))     # merge edits the records in place
    else:
        recs, _ = engine.scan(app.env, owned=engine.owned_files(app.state))
    learned = learn.load(app.env)
    live = learn.learn(app.env)
    if live:
        learned.update(live)
    engine.seen_ids(app, recs)      # a launcher claims the window its check saw
    recs = learn.merge(recs, learned)
    engine.sticky(app, recs)
    return recs


def cmd_learn(app, as_json=False, dry_run=False):
    from . import learn
    found = learn.learn(app.env)
    if found is None:
        raise AppglassError("learn: no niri session (niri msg -j windows failed)")
    if as_json:
        print(json.dumps(found, indent=2, sort_keys=True), file=app.out)
    else:
        for app_id in sorted(found):
            r = found[app_id]
            app.info("%-36s %-13s %s" % (app_id[:36], r["toolkit"],
                                         (r["evidence"] or ["no toolkit library mapped"])[0]))
    if dry_run or as_json:
        return
    p = learn.save(app.env, found)
    app.info("learned %d window%s: %s" % (len(found), "" if len(found) == 1 else "s",
                                         app.env.tilde(p)))


def cmd_detect(app, as_json=False):
    recs = detected(app)
    if as_json:
        print(json.dumps(recs, indent=2, sort_keys=True), file=app.out)
        return
    for r in recs:
        if r["nodisplay"] or not r["installed"]:
            continue
        print("%-36s %-13s %s" % (r["key"][:36], r["toolkit"],
                                  (r["evidence"] or ["no evidence"])[0]), file=app.out)


def main(argv=None, environ=None, out=None, err=None):
    ap = argparse.ArgumentParser(prog="appglass",
                                 description="Glass for desktop apps on niri + DMS.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("apply", help="write the glass files for installed apps")
    scope = a.add_mutually_exclusive_group()
    scope.add_argument("--only", help="comma-separated family names")
    scope.add_argument("--from-hook", action="store_true",
                       help="re-apply only the families already applied (the "
                            "matugen post_hook runs this on every theme change)")
    scope.add_argument("--all", action="store_true",
                       help="every detected app with a working adapter (families, "
                            "niri fallback, games)")
    a.add_argument("--adopt", action="store_true",
                   help="with --all: adopt the known hand-made files first")
    a.add_argument("--dry-run", action="store_true")
    a.add_argument("--quiet", action="store_true")
    a.add_argument("--list-changed", action="store_true",
                   help="print every file the run wrote, deleted or restored, one per "
                        "line (even with --quiet; the sync script reloads GTK and "
                        "Herdr only when theirs changed)")
    ad = sub.add_parser("adopt", help="hand known hand-made files to appglass (backed up)")
    ad.add_argument("paths", nargs="*", help="files to adopt (default: every one appglass "
                                             "has an owner for)")
    ad.add_argument("--dry-run", action="store_true")
    ad.add_argument("--rescue", action="store_true",
                    help="state.json lost with no saved one to restore: save the appglass "
                         "files on disk in a new ring entry, then record them again")
    r = sub.add_parser("remove", help="restore every file appglass touched")
    r.add_argument("--only", help="comma-separated family names")
    r.add_argument("--forget-away", action="store_true",
                   help="also forget the records of files whose folder is gone for good "
                        "(a deleted vault); nothing is written there")
    r.add_argument("--if-gone", metavar="FILE",
                   help="the DMS plugin's uninstall sweep: wait $APPGLASS_SWEEP_GRACE "
                        "seconds (default %g), then do nothing (exit %d) if FILE exists"
                        % (SWEEP_GRACE, EXIT_KEPT))
    dp = sub.add_parser("deps", help="the build tools the shims miss; --install gets them "
                                     "(pkexec and the package manager)")
    dp.add_argument("--install", action="store_true")
    sp = sub.add_parser("status", help="show colours, levels, applied families and app routes")
    sp.add_argument("--json", action="store_true", help="machine-readable status")
    sub.add_parser("levels", help="print the current levels as JSON")
    h = sub.add_parser("hook", help="matugen hook: re-apply on every DMS theme change")
    h.add_argument("action", choices=("install", "remove"))
    h.add_argument("--dry-run", action="store_true",
                   help="install: show what it would write, change nothing")
    d = sub.add_parser("detect", help="which toolkit draws each installed app (read-only)")
    d.add_argument("--json", action="store_true")
    lr = sub.add_parser("learn", help="record the toolkit of each open window (niri + /proc)")
    lr.add_argument("--json", action="store_true", help="print, do not save")
    lr.add_argument("--dry-run", action="store_true")
    g = sub.add_parser("get", help="print settings.json (or one dotted key) as JSON")
    g.add_argument("key", nargs="?")
    s_ = sub.add_parser("set", help="change one setting (refused while the DMS plugin "
                                    "manages them)")
    s_.add_argument("key", help="dotted key, e.g. fallback.mode or apps.steam.enabled")
    s_.add_argument("value", help="JSON value (true, 0.7, null) or a bare string")
    s_.add_argument("--apply", action="store_true", help="apply --all afterwards")
    y = sub.add_parser("sync", help="validate, save and apply full settings (the DMS "
                                    "plugin's call)")
    y.add_argument("--settings-file", required=True)
    y.add_argument("--dry-run", action="store_true")
    y.add_argument("--quiet", action="store_true")
    y.add_argument("--no-switch", action="store_true",
                   help="the plugin's start sync: its stored settings are saved and "
                        "applied, but count as no switch (nothing taken out), unless a "
                        "switch's sync did not finish")
    pl = sub.add_parser("plugin", help="link the DMS plugin (dms-plugin) into the DMS "
                        "plugins folder, or take the link out")
    pl.add_argument("action", choices=("install", "remove"))
    pl.add_argument("--dry-run", action="store_true")
    dr = sub.add_parser("doctor", help="check appglass's own files against the repo render "
                                       "(units, niri rule, owned files, plugin link)")
    dr.add_argument("--fix", action="store_true",
                    help="re-render what drifted (the ring keeps what it overwrites)")
    rs = sub.add_parser("restore", help="put back a backup ring entry (files and state.json)")
    rs.add_argument("id", nargs="?", help="the entry (default: the newest)")
    rs.add_argument("--list", action="store_true", help="list the ring, newest first")
    vf = sub.add_parser("verify", help="check an app's glass in a hidden session")
    vf.add_argument("key", nargs="?")
    vf.add_argument("--queue", action="store_true", help="check every queued app")
    lc = sub.add_parser("launch-check", help="(wrappers) watch one launch for a window")
    lc.add_argument("key")
    lc.add_argument("pid", type=int)
    fl = sub.add_parser("fail", help="record a failed glass launch of an app")
    fl.add_argument("key")
    fl.add_argument("reason", nargs="?")
    ks = sub.add_parser("keys", help="(wrappers) print the colour keys of an app")
    ks.add_argument("key")
    ks.add_argument("mode", choices=("dark", "light"))
    args = ap.parse_args(argv)
    err = err or sys.stderr
    quiet = getattr(args, "quiet", False)
    app = None
    lockf = None
    created = []
    # the sync script's hook run, as a process of its own (the recorder
    # patches os.stat and friends process-wide): nothing changed since the
    # last one that did nothing, nothing to do (inputs.py)
    hookrun = (argv is None and environ is None and args.cmd == "apply" and args.from_hook
               and quiet and not args.dry_run)
    try:
        env = Env(environ)
        if args.cmd == "remove" and args.if_gone:
            if args.only:
                raise AppglassError("remove: --if-gone takes no --only (it removes everything)")
            # the plugin's sweep: its folder looked deleted at unload; an
            # update (a re-clone) brings plugin.json back within the grace
            time.sleep(_seconds(env.environ.get("APPGLASS_SWEEP_GRACE"), SWEEP_GRACE))
            if os.path.lexists(args.if_gone):
                return EXIT_KEPT
        if hookrun:
            from . import inputs
            if inputs.fresh(env, sys.argv[1:]):
                return 0
            inputs.start(env)
        if args.cmd in ("keys", "launch-check"):
            # wrappers: never the lock while polling, never an error to the app
            from . import verify
            app = App(environ, out=out, err=err, quiet=args.cmd == "keys", lenient=True)
            app.event = True
            if lost_state_text(app):
                # the engine writes nothing over a lost state: no keys (the
                # wrapper starts the plain app), no launch recorded
                return 1 if args.cmd == "keys" else 0
            if args.cmd == "keys":
                return verify.cmd_keys(app, args.key, args.mode, app.out or sys.stdout)
            return verify.cmd_launch_check(app, args.key, args.pid)
        # verify takes the lock only around each result (verify.with_lock):
        # its hidden sessions can last minutes
        if ((args.cmd in ("apply", "remove", "hook", "set", "sync", "learn", "adopt",
                          "fail")
                and not getattr(args, "dry_run", False) and not getattr(args, "json", False))
                or (args.cmd == "doctor" and args.fix)
                or (args.cmd == "restore" and not args.list)):
            lockf, created = _lock(env)
        # restore, doctor and get run on an unreadable state.json (the
        # way out the error names)
        app = App(environ, out=out, err=err, quiet=quiet,
                  lenient=args.cmd in ("restore", "doctor", "get")
                  or (args.cmd == "adopt" and args.rescue))
        app.dry_run = getattr(args, "dry_run", False)
        app.typed = args.cmd in ("apply", "set") and not getattr(args, "from_hook", False)
        # S6: every run but a command the user typed is an event (sync is the
        # plugin's, doctor and status look, the hook re-applies): it never
        # reverts, removes or forgets a file (App.no_event)
        app.event = not (args.cmd in ("apply", "set", "remove", "adopt", "restore",
                                      "hook", "plugin")
                         and not getattr(args, "from_hook", False))
        rc = 0
        if args.cmd == "apply" and args.all:
            cmd_apply_all(app, dry_run=args.dry_run, adopt=args.adopt)
        elif args.cmd == "apply":
            if args.adopt:
                raise AppglassError("apply: --adopt goes with --all")
            cmd_apply(app, args.only, args.dry_run, from_hook=args.from_hook)
        elif args.cmd == "adopt" and args.rescue:
            if args.paths:
                raise AppglassError("adopt: --rescue takes no paths (it records every "
                                    "appglass file on disk)")
            cmd_rescue(app, dry_run=args.dry_run)
        elif args.cmd == "adopt":
            cmd_adopt(app, args.paths, dry_run=args.dry_run)
        elif args.cmd == "remove":
            cmd_remove(app, args.only, forget_away=args.forget_away)
        elif args.cmd == "status":
            if args.json:
                print(json.dumps(status_doc(app), indent=2, sort_keys=True), file=app.out)
            else:
                cmd_status(app)
        elif args.cmd == "levels":
            print(json.dumps(app.levels.as_dict()), file=app.out)
        elif args.cmd == "deps":
            rc = cmd_deps(app, install=args.install)
        elif args.cmd == "detect":
            cmd_detect(app, as_json=args.json)
        elif args.cmd == "learn":
            cmd_learn(app, as_json=args.json, dry_run=args.dry_run)
        elif args.cmd == "get":
            cmd_get(app, args.key)
        elif args.cmd == "set":
            cmd_set(app, args.key, args.value, apply_after=args.apply)
        elif args.cmd == "sync":
            cmd_sync(app, args.settings_file, dry_run=args.dry_run,
                     no_switch=args.no_switch)
        elif args.cmd == "doctor":
            rc = cmd_doctor(app, fix=args.fix)
        elif args.cmd == "restore":
            cmd_restore(app, args.id, list_only=args.list)
        elif args.cmd == "plugin":
            from . import plugin
            (plugin.install if args.action == "install" else plugin.remove)(
                app, dry_run=args.dry_run)
        elif args.cmd == "verify":
            from . import verify
            if bool(args.key) == bool(args.queue):
                raise AppglassError("verify: give one app key, or --queue")
            refuse_orphans(app)
            rc = verify.cmd_verify(app, args.key, queue=args.queue)
        elif args.cmd == "fail":
            from . import verify
            refuse_orphans(app)
            rc = verify.cmd_fail(app, args.key, args.reason)
        elif args.cmd == "hook":
            from . import hook
            if args.action == "install":
                hook.install(app, dry_run=args.dry_run)
            elif args.dry_run:
                raise AppglassError("hook: --dry-run goes with install")
            else:
                hook.remove(app)
        if args.cmd == "apply" and app.typed and not args.dry_run:
            from . import hook
            hook.refresh(app)   # the hook's files follow the repo (an old fade daemon goes)
            if hook.installed(app):
                from . import rescue
                rescue.refresh(app)     # the sweep's CLI copy follows the repo too
        if args.cmd == "apply" and args.list_changed and not args.dry_run:
            for p in app.changed:
                print(p, file=app.out)
        if lockf is not None:
            # an old unit stops (the fade daemon would restart every 3 s)
            from . import hook
            hook.stop_legacy(app)
            _unlock(env, lockf, created, app)
            lockf = None
        if hookrun:
            # (a queued check starts appglass-verify.service: a program, so
            # that run is not cacheable either)
            # (nothing applied, no state: after a full remove the cache it
            # took out stays out; the next run costs a full one, still a no-op)
            inputs.save(env, sys.argv[1:], rc == 0 and not app.errors and not app.changed
                        and bool(app.state.owners))
        return 1 if app.errors else rc
    except AppglassError as ex:
        print("appglass: %s" % ex, file=err)
        return ex.exit_code
    except OSError as ex:
        if ex.errno in (errno.EACCES, errno.EROFS, errno.EPERM):
            print("appglass: %s" % ex, file=err)
            return 1
        raise
    finally:
        if lockf is not None:
            try:
                _unlock(Env(environ), lockf, created, app, failed=True)
            except AppglassError:
                pass
        if hookrun:
            from . import inputs
            inputs.save(Env(environ), sys.argv[1:], False)     # no-op after a save
