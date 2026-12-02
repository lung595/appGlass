"""ck-shim: VectorCraft (vectorcraft, egui / winit / wgpu), ArtCraft's GPU route.

VectorCraft comes from the makers of the ArtCraft Launcher and draws the same
way (egui on wgpu, Vulkan), so it takes the artcraft family's GPU route with
its own keys (on by default, live once its hidden check passes;
apps.vectorcraft.enabled=false switches it off): the explicit layer
VK_LAYER_APPGLASS_glass asks for a PRE_MULTIPLIED swapchain and colour-keys
VectorCraft's own dark surfaces to the glass levels before each present, and
appglass-ck.so drops the whole-window opaque region winit sends and scrubs the
wrapper's env from the programs VectorCraft starts. No CPU route: without a
Vulkan device that is not the CPU (or with no layer built) the wrapper starts
VectorCraft plain (a drawing app on llvmpipe would crawl).

VectorCraft keeps its own dark theme whatever the system scheme says, so the
keys are its dark surfaces only. It is a drawing app: a shape filled with a
colour close to a key (a dark blue-grey) turns glass with the panels; an
artboard is white by default.

Files (owned; adopted hand files restored by remove):
  ~/.local/lib/appglass/vectorcraft/appglass-ck.so        (stamp: source + gcc)
  ~/.local/lib/appglass/vectorcraft/appglass-ck.c         its source, for reference
  ~/.local/lib/appglass/vectorcraft/vk/libappglass-vk.so  the layer, its manifest
  ~/.local/lib/appglass/vectorcraft/vk/appglass-vk.json   and the device probe
  ~/.local/lib/appglass/vectorcraft/vk/appglass-vkprobe   (artcraft's sources)
  ~/.local/bin/appglass-vectorcraft                       the launch wrapper
  ~/.local/share/applications/ai.storyteller.vectorcraft.desktop -> the wrapper
"""

from . import artcraft

NAME = "vectorcraft"
ADAPTER = "ck-shim"
OPT_IN = True
KEYS = ("ai.storyteller.vectorcraft",)
# the colour keys (VectorCraft 0.25 has one dark theme), seeded into
# ~/.cache/appglass/keys/<key>/<version>/dark.json (appglass keys): the canvas
# and its cards, the tool and panel bars, the menu bar
KEY_DEFAULTS = {"dark": (("21262f", "content"), ("313640", "content"), ("272c36", "bar"),
                         ("1b1f27", "bar"))}
APP_IDS = [r"^ai\.storyteller\.vectorcraft$"]
APP = "vectorcraft"
COMMAND = "vectorcraft"
DESKTOP = "ai.storyteller.vectorcraft.desktop"
WRAPPER = "appglass-vectorcraft"


def installed(env):
    return bool(env.which(COMMAND))


def apply(ctx):
    return artcraft.apply(ctx, APP, WRAPPER, DESKTOP, COMMAND,
                          "VectorCraft starts without glass (it has no CPU route)")
