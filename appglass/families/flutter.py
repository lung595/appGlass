"""ck-shim, generic: every Flutter Linux app (the GTK embedder,
libflutter_linux_gtk.so) the engine routes here, a host install or a
flatpak. LocalSend keeps its own family (localsend: its keys by hand,
its theme setting read at launch).

The engine finds the apps by toolkit (detect: libflutter_linux_gtk.so or
data/flutter_assets next to the binary), not by a list. The route loads
code into the app (an LD_PRELOAD), so it is injected (OPT_IN): each app
goes live once the hidden-session check passed for its version (engine
gate per fingerprint), or when you switch it on yourself.

A Flutter app paints its own opaque background, so appglass-ck.so (the
colour-key shim) keys the app's own background colours to the glass
levels. No hand-made key table fits every app: the hidden check learns
them (LEARN_KEYS, keylearn) from one plain shot of the window, stores
them per app version and colour scheme
(~/.cache/appglass/keys/<key>/<fp>/<mode>.json), then shoots the window
again with them and judges that one. The wrapper starts the plain app
while there are no keys for the scheme in use (a scheme switch: plain
until the next check of that scheme).

Files (all owned, removed by remove):
  ~/.local/lib/appglass/flutter/appglass-ck.so   the shim (stamp: source + gcc)
  ~/.local/lib/appglass/flutter/appglass-ck.c    its source, for reference
  ~/.local/bin/appglass-flutter                  the launch wrapper (<key> <command> ...)
  ~/.local/share/applications/<app>.desktop      Exec= appglass-flutter <key> <the app's Exec>
"""

import os

from .. import detect, shims
from ..core import Conflict
from . import webkit

NAME = "flutter"
ADAPTER = "ck-shim"
# glass reaches the app only through its launcher override
LAUNCHER = True
# the engine routes every Flutter app here (ctx.records()); the toolkit it takes
# (adapters.generic_family)
GENERIC = True
TOOLKIT = "flutter"
# an app it refuses (another ck-shim toolkit: iced, winit, slint...) keeps the fallback look
REFUSED_FALLBACK = True
# a preload: each app is checked in the hidden session first (engine gate)
OPT_IN = True
# the hidden check learns the colour keys from a plain shot (verify.run_harness)
LEARN_KEYS = True
KEYS = ()
APP_IDS = []
LIB = "flutter"
WRAPPER = "appglass-flutter"

# the hidden check runs it off the network and away from the system and
# session buses, as the generic WebKit route does
verify_mask = webkit.verify_mask
launcher = webkit.launcher


def installed(env):
    return False      # installed when the engine routes an app here (core.installed)


def accepts(rec):
    """None for a Flutter app the preload reaches (its binary, or flatpak
    run), else why not."""
    if rec.get("toolkit") != "flutter":
        return "not a Flutter app (%s): the colour-key shim has no keys for it" % (
            rec.get("toolkit") or "unknown")
    if rec.get("user_only"):
        return "a launcher of yours with no system one: left as it is"
    if rec.get("flatpak"):
        return None
    if _runs_env(rec.get("path")):
        # the shim loads in env, which starts the app without it
        return "the launcher runs env: the preload would not reach the app"
    exe = rec.get("exec")
    if exe and os.path.isfile(exe) and not detect.is_elf(exe):
        # the shim stays in the first process it loads in and scrubs itself
        # from the environment of what that starts (appglass-ck.c)
        return "launcher is a script: the preload does not reach the app (point Exec= at the binary)"
    return None


def _runs_env(path):
    """True when the launcher's Exec= starts env (env VAR=val app)."""
    if not path or not os.path.isfile(path):
        return False
    try:
        argv = detect.parse_desktop(path).get("Exec", "").split()
    except OSError:
        return False
    return bool(argv) and os.path.basename(argv[0]) == "env"


def apply(ctx):
    paths = [shims.c_shim(ctx, ADAPTER, LIB, "appglass-ck.c", "appglass-ck.so")]
    paths += shims.copy(ctx, ADAPTER, LIB, ("appglass-ck.c",))
    w = shims.wrapper(ctx, ADAPTER, WRAPPER)
    paths.append(w)
    # held opaque by the engine (S7) or switched off: a launcher written
    # before goes back to the system text
    for rec in ctx.records(plain=True) + ctx.switched_off():
        did = rec["desktop_id"]
        if ctx.owns(ctx.data_path("applications", did)):
            p = ctx.desktop_override(did, lambda t: t)
            if p:
                paths.append(p)
    # updated since its check (stale): the launcher stays ours, the wrapper
    # starts the plain app by the engine's plain/ marker
    ids = []
    for live, recs in ((False, ctx.stale()), (True, ctx.records())):
        for rec in recs:
            try:
                p = ctx.desktop_override(rec["desktop_id"],
                                         lambda t, k=rec["key"]: launcher(t, w, k))
            except Conflict as ex:
                ctx.warn("%s: %s" % (rec["key"], ex))
                continue
            if p:
                paths.append(p)
                if live:
                    ids += [x for x in rec.get("app_ids") or () if x not in ids]
    ctx.app_ids = ids
    return paths
