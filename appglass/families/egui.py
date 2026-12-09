"""ck-shim, generic: every egui app drawn with wgpu (eframe on Vulkan) the
engine routes here, a host install. ArtCraft, VectorCraft and WordCraft keep
their own families (their keys by hand).

The engine finds the apps by toolkit (detect: the eframe or egui crate in the
binary), not by a list; this family takes the ones whose binary carries wgpu
(wgpu-hal). The route loads code into the app (an LD_PRELOAD and a Vulkan
layer), so it is injected (OPT_IN): each app goes live once the hidden-session
check passed for its version (engine gate per fingerprint), or when you switch
it on yourself.

It is ArtCraft's GPU route (docs/artcraft-gpu.md) with learned keys: wgpu stays
on Vulkan, the explicit layer VK_LAYER_APPGLASS_glass asks for a PRE_MULTIPLIED
swapchain and colour-keys the app's own background colours to the glass levels
before each present, and appglass-ck.so drops the whole-window opaque region
winit sends. The hidden check learns the keys (LEARN_KEYS, keylearn) from one
plain shot of the window, per app version and colour scheme
(~/.cache/appglass/keys/<key>/<fp>/<mode>.json), as the generic Flutter route
does. No CPU route: without a Vulkan device that is not the CPU (or with no
layer built) the wrapper starts the plain app.

Refused (the fallback look): egui on OpenGL (glow: its EGL surface has no
alpha), a flatpak (the layer does not reach into the sandbox), a launcher that
runs a script or env (the preload would not reach the app).

Files (all owned, removed by remove):
  ~/.local/lib/appglass/egui/appglass-ck.so        the shim (stamp: source + gcc)
  ~/.local/lib/appglass/egui/appglass-ck.c         its source, for reference
  ~/.local/lib/appglass/egui/vk/libappglass-vk.so  the layer, its manifest
  ~/.local/lib/appglass/egui/vk/appglass-vk.json   and the device probe
  ~/.local/lib/appglass/egui/vk/appglass-vkprobe   (artcraft's sources)
  ~/.local/bin/appglass-egui                       the launch wrapper (<key> <command> ...)
  ~/.local/share/applications/<app>.desktop        Exec= appglass-egui <key> <the app's Exec>
"""

import functools
import os
import re

from .. import detect, shims
from ..core import Conflict
from . import artcraft, flutter, webkit

NAME = "egui"
ADAPTER = "ck-shim"
# the toolkit the engine routes here (adapters.generic_family)
TOOLKIT = "egui"
LAUNCHER = True
GENERIC = True
REFUSED_FALLBACK = True
OPT_IN = True
LEARN_KEYS = True
KEYS = ()
APP_IDS = []
LIB = "egui"
WRAPPER = "appglass-egui"
WGPU = re.compile(rb"wgpu-hal-\d|wgpu_hal")

verify_mask = webkit.verify_mask
launcher = webkit.launcher


def installed(env):
    return False      # installed when the engine routes an app here (core.installed)


@functools.lru_cache(maxsize=64)
def _wgpu(path, _stamp):
    f, m = detect._mapped(path)
    if m is None:
        return False
    try:
        return WGPU.search(m) is not None
    finally:
        m.close()
        f.close()


def wgpu(path):
    """True when the binary at path carries wgpu (its crate paths)."""
    try:
        st = os.stat(path)
    except OSError:
        return False
    return _wgpu(path, (st.st_mtime_ns, st.st_size))


def accepts(rec):
    """None for a host egui app on wgpu the preload and the layer reach, else why not."""
    if rec.get("toolkit") != TOOLKIT:
        return "not an egui app (%s): no keys for it" % (rec.get("toolkit") or "unknown")
    if rec.get("user_only"):
        return "a launcher of yours with no system one: left as it is"
    if rec.get("flatpak"):
        return "an egui flatpak: the Vulkan layer does not reach into the sandbox"
    if flutter._runs_env(rec.get("path")):
        return "the launcher runs env: the preload would not reach the app"
    exe = rec.get("exec")
    if not exe or not os.path.isfile(exe):
        return "its binary was not found"
    if not detect.is_elf(exe):
        return "launcher is a script: the preload does not reach the app (point Exec= at the binary)"
    if not wgpu(exe):
        return "egui on OpenGL (glow), not wgpu: the glass layer is Vulkan only"
    return None


def apply(ctx):
    paths = [shims.c_shim(ctx, ADAPTER, LIB, "appglass-ck.c", "appglass-ck.so")]
    paths += shims.copy(ctx, ADAPTER, LIB, ("appglass-ck.c",))
    # no CPU route: without the layer there is no glass at all. No Vulkan headers is a
    # missing build need (the check is unverifiable and retried once they are installed),
    # never a check that judges the plain app
    try:
        paths += artcraft.layer(ctx, LIB)
    except shims.MissingTools:
        raise
    except Conflict as ex:
        if shims.missing(ctx.env, ["vulkan"]):
            raise shims.MissingTools(ctx.env, "the Vulkan glass layer", ["vulkan"]) from ex
        raise
    w = shims.wrapper(ctx, ADAPTER, WRAPPER)
    paths.append(w)
    # held opaque by the engine or switched off: a launcher written before
    # goes back to the system text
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
