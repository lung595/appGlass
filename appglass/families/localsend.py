"""ck-shim: LocalSend (Flutter): the host package (localsend_app, the
Fedora/AUR/deb builds) or the flatpak org.localsend.localsend_app.

A forced adapter (on by default, live once its hidden check passes;
apps.localsend.enabled=false switches it off). appglass-ck.so (LD_PRELOAD, built from
shims/ck-shim with gcc) colour-keys LocalSend's own background colours to
the glass levels. The wrapper starts the host binary when there is one,
else the flatpak (the lib dir passed read-only for that run only, no
flatpak override), and picks the keys from LocalSend's theme setting.

Files (owned; adopted hand files restored by remove):
  ~/.local/lib/appglass/localsend/appglass-ck.so   (stamp: source + gcc)
  ~/.local/lib/appglass/localsend/appglass-ck.c    its source, for reference
  ~/.local/bin/appglass-localsend                  the launch wrapper (levels at launch)
  ~/.local/share/applications/org.localsend.localsend_app.desktop -> the wrapper

Only LocalSend (ArtCraft is the artcraft family, any other Flutter app
the flutter family, with learned keys).
"""

from .. import detect, shims

NAME = "localsend"
ADAPTER = "ck-shim"
OPT_IN = True
FLATPAK = "org.localsend.localsend_app"
COMMAND = "localsend_app"      # the host package's binary
KEYS = (FLATPAK,)
# the colour keys per mode (LocalSend's default palette), seeded into
# ~/.cache/appglass/keys/<key>/<version>/<mode>.json (appglass keys)
# (light bar: e9efed up to 1.18, e8f4f0 from 1.19)
KEY_DEFAULTS = {"light": (("f4fbf8", "content"), ("e9efed", "bar"), ("e8f4f0", "bar")),
                "dark": (("0e1513", "content"), ("1a2120", "bar"))}
APP_IDS = [r"^org\.localsend\.localsend_app$"]
APP = "localsend"
WRAPPER = "appglass-localsend"


def installed(env):
    return detect.flatpak_app(env, FLATPAK) is not None or bool(env.which(COMMAND))


def apply(ctx):
    paths = [shims.c_shim(ctx, ADAPTER, APP, "appglass-ck.c", "appglass-ck.so")]
    paths += shims.copy(ctx, ADAPTER, APP, ("appglass-ck.c",))
    w = shims.wrapper(ctx, ADAPTER, WRAPPER)
    paths.append(w)
    # the flatpak's launcher, or the host package's (the same id)
    p = shims.launcher(ctx, FLATPAK + ".desktop", w, app_id=FLATPAK, command=COMMAND)
    if p:
        paths.append(p)
    return paths
