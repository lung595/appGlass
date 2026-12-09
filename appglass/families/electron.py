"""electron-loader, generic: every Electron app no family lists (Signal,
Slack, Element, VS Code, ...: an AppImage, a directory install or a flatpak)
the engine routes here. Obsidian, Discord, Feishin and VSCodium keep their
own families.

The engine finds the apps by toolkit (detect: resources/app.asar next to the
binary, or inside the AppImage), not by a list. Most Electron apps refuse a
hook from outside (their fuses turn NODE_OPTIONS and --inspect off), so the
glass runs from a user-owned copy of the app: the wrapper has agl-copy.py
make it (an AppImage unpacked by its own runtime, a directory install copied
with reflinks) in $XDG_CACHE_HOME/appglass/electron/<key>/, with the app's
app.asar renamed _app.asar and a loader asar in its place. The loader
installs agl-hook.js (the window background cleared, the page CSS and
script) and starts the app's own main script. The installed app is never
changed; an update makes a new copy at the next launch. A flatpak's copy is
made of its deploy's files/ (its /app) and runs as its /app: the wrapper
adds --app-path, the lib dir read only and the hook's variables to that
flatpak run only (no flatpak override is written). It loads code into
the app, so it is injected (OPT_IN): each app goes live once the hidden
check passed for its version, or when you switch it on yourself.

The page is marked by its own colours (webkit-glass.js, shared with the
webkit family: the page colour at the content level, large boxes of another
colour at the bar level, popups and text untouched), so no app needs a
stylesheet of its own. A VS Code build (out/vs/workbench in its folder: VS
Code, Code - OSS) gets the VS Code stylesheet of the vscodium family instead
(electron-vscode.css, its palette filled in on apply, its levels at launch).

A launcher of yours with no system one (an AppImage's, written by a software
center) is edited in place, backed up and restored on remove; a system
launcher gets an override.

Files (owned, removed by remove):
  ~/.local/lib/appglass/electron/agl-copy.py, agl-loader.js, agl-hook.js
  ~/.local/lib/appglass/electron/electron-glass.js
  ~/.local/lib/appglass/electron/electron-glass.css.tmpl
  ~/.local/lib/appglass/electron/electron-glass.css   rendered on apply and at launch
  ~/.local/lib/appglass/electron/electron-vscode.css.tmpl, electron-vscode.css   the same
  ~/.local/bin/appglass-electron                      the launch wrapper (<key> <command> ...)
  ~/.local/share/applications/<app>.desktop           Exec= appglass-electron <key> <the app's Exec>
The copies ($XDG_CACHE_HOME/appglass/electron) are not owned files: remove
deletes the folder (drop_cache).
"""

import os
import re
import shutil

from .. import detect, shims
from ..core import Conflict
from . import vscodium

NAME = "electron"
ADAPTER = "electron-loader"
LAUNCHER = True
# a launcher of yours with no system one is edited in place (an AppImage's)
USER_LAUNCHER = True
GENERIC = True
OPT_IN = True
# an Electron app it does not take (a flatpak, a launcher script elsewhere, a
# guess from a name) keeps the fallback look Electron apps had before the route
REFUSED_FALLBACK = True
KEYS = ()
APP_IDS = []
LIB = "electron"
WRAPPER = "appglass-electron"
# lib file name -> (adapter dir, source name)
FILES = {
    "agl-copy.py": ("electron-loader", "agl-copy.py"),
    "agl-loader.js": ("electron-loader", "agl-loader.js"),
    "agl-hook.js": ("electron-hook", "agl-hook.js"),
    "electron-glass.js": ("webkit-shim", "webkit-glass.js"),
    "electron-glass.css.tmpl": ("webkit-shim", "webkit-glass.css.tmpl"),
}


def installed(env):
    return False      # installed when the engine routes an app here (core.installed)


def store(env):
    return env.cache_path("appglass", "electron")


def _agl_copy():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "appglass_agl_copy", os.path.join(shims.SHIMS, "electron-loader", "agl-copy.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def drop_cache(env, keep=()):
    """remove: the copies go with the family's files, but one an app still
    runs from (it goes at that app's next glass launch, or by hand). apply:
    the copies of the apps not in keep (a check that did not pass, an app
    switched off or gone)."""
    d = store(env)
    if not os.path.isdir(d) or os.path.islink(d):
        return False
    env.guard(d)
    agl = _agl_copy()
    for k in sorted(os.listdir(d)):
        kd = os.path.join(d, k)
        if k not in keep and os.path.isdir(kd) and not os.path.islink(kd):
            agl.prune(kd, None)
    for dp, _, _ in sorted(os.walk(d), key=lambda w: -len(w[0])):
        try:
            os.rmdir(dp)
        except OSError:
            pass
    return True


def _launch_target(rec):
    """The file the launcher starts (the first word of its Exec=), or None."""
    path = rec.get("path")
    if not path or not os.path.isfile(path):
        return None
    argv = detect.exec_argv(detect.parse_desktop(path).get("Exec", ""))
    if not argv:
        return None
    return argv[0] if os.path.isabs(argv[0]) else shutil.which(argv[0])


def _flatpak_files(env, rec):
    """A flatpak's deploy files/ dir (its /app), or None."""
    path = rec.get("path")
    if not path or not os.path.isfile(path):
        return None
    e = detect.parse_desktop(path)
    fid = e.get("X-Flatpak") or detect.flatpak_id(detect.exec_argv(e.get("Exec", "")))
    info = detect.flatpak_app(env, fid) if fid else None
    return info["files"] if info else None


def accepts(rec):
    """None for an Electron flatpak, or a host Electron app whose launcher
    starts an AppImage, or a file of the directory that holds
    resources/app.asar (or the one above), else why not."""
    if rec.get("flatpak"):
        return None
    t = _launch_target(rec)
    if not t or not os.path.exists(t):
        return "its launcher starts nothing appglass can find"
    if detect.is_appimage(os.path.realpath(t)):
        return None
    d = os.path.dirname(os.path.realpath(t))
    if not any(os.path.isfile(os.path.join(dd, "resources", "app.asar"))
               for dd in (d, os.path.dirname(d))):
        return ("its launcher starts %s, not a file of the app's folder (point Exec= at the "
                "app itself)" % os.path.basename(t))
    return None


def verify_mask(rec):
    """The hidden check runs the app off the network, the system bus and
    the real session bus hidden (the base mask)."""
    return {"hide": [], "nonet": True}


def verify_env(env, rec):
    """The hidden session builds or reuses the copy in the real store (on
    disk: a copy in the throwaway HOME would sit in the runtime dir's tmpfs)."""
    return {"APPGLASS_ELECTRON_STORE": store(env)}


def verify_prepare(env, rec, home):
    """The copy, built before the hidden session waits for the window (an
    AppImage unpacks for seconds): the wrapper's own agl-copy.py call, from
    the staged lib in the throwaway HOME (the same bytes, so the same copy)."""
    t = _flatpak_files(env, rec) if rec.get("flatpak") else _launch_target(rec)
    if not t:
        return None
    lib = os.path.join(home, ".local", "lib", "appglass", LIB)
    return ["python3", "-I", os.path.join(lib, "agl-copy.py"), os.path.join(store(env), rec["key"]),
            t, lib]


# the first-run state of the apps it knows, so the hidden check shoots the
# app and not its first-run dialog: {key: {path under HOME: bytes}}
SEEDS = {
    # the flatpak's launcher script asks about the password store in a zenity
    # dialog until Signal has a config.json; Signal takes {} and adds its key
    "org.signal.Signal": {".var/app/org.signal.Signal/config/Signal/config.json": b"{}\n"},
    # VS Code 1.149's sign-in onboarding, a modal over the whole workbench
    "com.visualstudio.code": {".var/app/com.visualstudio.code/config/Code/User/settings.json":
                              b'{"workbench.welcomePage.experimentalOnboarding": false}\n'},
}


def verify_seed(env, rec):
    return dict(SEEDS.get(rec.get("key"), {}))


def css(ctx):
    lv = shims.levels(ctx)
    return shims.fill(shims.source("webkit-shim", "webkit-glass.css.tmpl").decode("utf-8"),
                      [("content", shims.jq_pct(lv["content"])),
                       ("bar_over", shims.jq_pct(lv["bar_over_content"]))])


def vscode_tmpl(ctx):
    """The vscodium family's stylesheet with the palette filled in; the
    wrapper fills the levels at launch."""
    return shims.fill(shims.source(vscodium.ADAPTER, vscodium.TMPL).decode("utf-8"),
                      [(r, shims.rgb(ctx, r, fb)) for r, fb in vscodium.ROLES])


def launcher(text, wrapper_path, key):
    """Every Exec= line starts the app through the wrapper (its key first)."""
    pre = "%s %s " % (shims.desktop_quote(wrapper_path), shims.desktop_quote(key))
    out = []
    for line in text.splitlines(True):
        if line.startswith("Exec=") and line[5:].strip() and not line.startswith("Exec=" + pre):
            line = "Exec=" + pre + line[5:]
        out.append(line)
    return "".join(out)


def unwrap(text, wrapper_path):
    """The launcher with the wrapper taken out of every Exec= line."""
    q = re.escape(shims.desktop_quote(wrapper_path))
    return re.sub(r"(?m)^Exec=%s (?:\"[^\"]*\"|\S+) " % q, "Exec=", text)


def undo(env, path, text):
    return unwrap(text, shims.bin_path(env, WRAPPER))


def _write_launcher(ctx, rec, fn):
    """The launcher of rec through fn(text): an override of the system one,
    else the user's own launcher edited (backed up)."""
    did = rec["desktop_id"]
    if ctx.system_desktop(did) is not None:
        return ctx.desktop_override(did, fn)
    p = rec.get("path")
    if not p or os.path.islink(p):
        raise Conflict("%s is a symlink; left untouched" % ctx.env.tilde(p or did))
    w = shims.bin_path(ctx.env, WRAPPER)
    return ctx.edit_text(p, lambda t: fn(unwrap(t, w)), undo=lambda t: unwrap(t, w))


def apply(ctx):
    env = ctx.env
    paths = [ctx.write_owned(shims.lib_dir(env, LIB, n), shims.source(a, s))
             for n, (a, s) in sorted(FILES.items())]
    paths.append(ctx.write_owned(shims.lib_dir(env, LIB, "electron-glass.css"), css(ctx)))
    paths.append(ctx.write_owned(shims.lib_dir(env, LIB, "electron-vscode.css.tmpl"),
                                 vscode_tmpl(ctx)))
    paths.append(ctx.write_owned(shims.lib_dir(env, LIB, "electron-vscode.css"), vscodium.css(ctx)))
    w = shims.wrapper(ctx, "electron-loader", WRAPPER)
    paths.append(w)
    # held opaque (a failed check) or switched off: the launcher starts the plain app again
    for rec in ctx.records(plain=True) + ctx.switched_off():
        did = rec["desktop_id"]
        if ctx.owns(ctx.data_path("applications", did)) or ctx.owns(rec.get("path") or ""):
            try:
                p = _write_launcher(ctx, rec, lambda t: unwrap(t, w))
            except Conflict as ex:
                ctx.warn("%s: %s" % (rec["key"], ex))
                continue
            if p:
                paths.append(p)
    ids = []
    live = ctx.records()
    # stale ones keep the wrapper (it starts the plain app by the plain/ marker)
    for rec in ctx.stale() + live:
        try:
            p = _write_launcher(ctx, rec, lambda t, k=rec["key"]: launcher(t, w, k))
        except Conflict as ex:
            ctx.warn("%s: %s" % (rec["key"], ex))
            continue
        if p and p not in paths:
            paths.append(p)
        if rec in live:
            ids += [x for x in rec.get("app_ids") or () if x not in ids]
    ctx.app_ids = ids
    if ctx.candidate is None and not getattr(ctx.app, "dry_run", False):
        # a real apply only: the hidden check's plan (verify.candidate) and a dry run delete nothing
        drop_cache(env, keep={r["key"] for r in ctx.stale() + live})
    return paths
