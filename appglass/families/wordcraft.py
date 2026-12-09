"""ck-shim: WordCraft (wordcraft, egui / winit / wgpu), ArtCraft's GPU route.

WordCraft comes from the makers of the ArtCraft Launcher and VectorCraft and
draws the same way (egui on wgpu, Vulkan), so it takes the artcraft family's
GPU route with its own keys, like VectorCraft (on by default, live once its
hidden check passes; apps.wordcraft.enabled=false switches it off): the
explicit layer VK_LAYER_APPGLASS_glass asks for a PRE_MULTIPLIED swapchain and
colour-keys WordCraft's own dark surfaces to the glass levels before each
present, and appglass-ck.so drops the whole-window opaque region winit sends
and scrubs the wrapper's env from the programs WordCraft starts. No CPU route:
without a Vulkan device that is not the CPU (or with no layer built) the
wrapper starts WordCraft plain.

WordCraft follows the system colour scheme (its theme "system"): the wrapper
reads the scheme as the generic Flutter route does. The hand keys are its dark
surfaces; for a light scheme the hidden check learns the keys from a plain shot
(LEARN_KEYS, as for any Flutter app), and until then WordCraft starts plain.
The page is white and never a key: the document stays opaque.

Files (owned; adopted hand files restored by remove):
  ~/.local/lib/appglass/wordcraft/appglass-ck.so        (stamp: source + gcc)
  ~/.local/lib/appglass/wordcraft/appglass-ck.c         its source, for reference
  ~/.local/lib/appglass/wordcraft/vk/libappglass-vk.so  the layer, its manifest
  ~/.local/lib/appglass/wordcraft/vk/appglass-vk.json   and the device probe
  ~/.local/lib/appglass/wordcraft/vk/appglass-vkprobe   (artcraft's sources)
  ~/.local/bin/appglass-wordcraft                       the launch wrapper
  ~/.local/share/applications/ai.storyteller.wordcraft.desktop -> the wrapper
"""

from . import artcraft

NAME = "wordcraft"
ADAPTER = "ck-shim"
OPT_IN = True
# keys for a scheme with no KEY_DEFAULTS (light) are learned by the hidden check
LEARN_KEYS = True
KEYS = ("ai.storyteller.wordcraft",)
# the colour keys (WordCraft 0.20 dark theme), seeded into
# ~/.cache/appglass/keys/<key>/<version>/dark.json (appglass keys): the canvas
# around the page, the ribbon, and the title, tab, ruler and status bars
KEY_DEFAULTS = {"dark": (("141414", "content"), ("2c2c2c", "bar"), ("1f1f1f", "bar"))}
APP_IDS = [r"^ai\.storyteller\.wordcraft$"]
APP = "wordcraft"
COMMAND = "wordcraft"
DESKTOP = "ai.storyteller.wordcraft.desktop"
WRAPPER = "appglass-wordcraft"


def installed(env):
    return bool(env.which(COMMAND))


def apply(ctx):
    return artcraft.apply(ctx, APP, WRAPPER, DESKTOP, COMMAND,
                          "WordCraft starts without glass (it has no CPU route)")
