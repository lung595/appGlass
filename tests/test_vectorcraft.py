"""VectorCraft (family vectorcraft): ArtCraft's GPU route with its own keys
and names, and no CPU route (it starts plain without a Vulkan GPU)."""

import os
import re
import shutil
import subprocess
import tempfile
import unittest

from fixtures.shimcase import ShimCase

L = ".local/lib/appglass/vectorcraft/"


class VectorCraft(ShimCase, unittest.TestCase):
    FAMILY = "vectorcraft"
    KEY = "ai.storyteller.vectorcraft"
    BINS = ("vectorcraft",)
    SYSTEM = "ai.storyteller.vectorcraft.desktop"
    LAUNCHER = ".local/share/applications/ai.storyteller.vectorcraft.desktop"
    FILES = {L + "appglass-ck.so": 0o755, L + "appglass-ck.c": 0o644,
             L + "vk/libappglass-vk.so": 0o755, L + "vk/appglass-vk.json": 0o644,
             L + "vk/appglass-vkprobe": 0o755, ".local/bin/appglass-vectorcraft": 0o755}
    BUILDS = 3            # the colour-key shim, the Vulkan layer and its device probe
    REBUILDS = 1
    WRAPPER = ".local/bin/appglass-vectorcraft"

    def test_launcher_keeps_its_arguments(self):
        self.enable()
        self.apply()
        text = self.w.sb.read(self.w.user(self.LAUNCHER))
        self.assertEqual(re.findall(r"(?m)^Exec=(.*)$", text),
                         [self.w.user(".local/bin/appglass-vectorcraft") + " %F"])

    def wrapped(self, env=(), gpu=True, rm=()):
        """the installed wrapper around a stub VectorCraft, the probe answering as on a host
        with a Vulkan GPU (gpu False: only lavapipe): the route it took"""
        d = tempfile.mkdtemp(prefix="appglass-wr-")
        self.addCleanup(shutil.rmtree, d, True)
        probe = self.w.user(L + "vk/appglass-vkprobe")
        with open(probe, "w") as f:
            f.write("#!/bin/sh\n%s\n" % ("echo 'gpu Fake GPU'" if gpu else
                                         "echo 'cpu llvmpipe (LLVM 99)'; exit 1"))
        app = os.path.join(d, "app")
        with open(app, "w") as f:
            f.write("#!/bin/sh\nprintf '%s\\n' \"WGPU_BACKEND=${WGPU_BACKEND:-}\" "
                    "\"VK_INSTANCE_LAYERS=${VK_INSTANCE_LAYERS:-}\" \"APPGLASS_KEYS=${APPGLASS_KEYS:-}\" "
                    "\"LD_PRELOAD=${LD_PRELOAD:-}\" \"ARGS=$*\" > \"$OUT\"\n")
        os.chmod(app, 0o755)
        text, n = re.subn(r"(?m)^BIN=.*$", "BIN='%s'" % app,
                          self.w.sb.read(self.w.user(self.WRAPPER)))
        self.assertEqual(n, 1)
        w = os.path.join(d, "wrapper")
        with open(w, "w") as f:
            f.write(text)
        for rel in rm:
            os.remove(self.w.user(rel))
        e = {"PATH": "/usr/bin:/bin", "HOME": self.w.sb.home,
             "XDG_CACHE_HOME": os.path.join(d, "cache"), "OUT": os.path.join(d, "out")}
        e.update(env)
        r = subprocess.run(["sh", w, "a.svg"], env=e, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(os.path.join(d, "out")) as f:
            got = dict(l.split("=", 1) for l in f.read().splitlines())
        self.assertEqual(got["ARGS"], "a.svg")
        if got["WGPU_BACKEND"] == "vulkan":
            self.assertEqual(got["VK_INSTANCE_LAYERS"], "VK_LAYER_APPGLASS_glass")
            self.assertIn(L + "appglass-ck.so", got["LD_PRELOAD"])
            self.assertTrue(got["APPGLASS_KEYS"].startswith("21262f:"), got["APPGLASS_KEYS"])
            return "gpu"
        self.assertEqual((got["APPGLASS_KEYS"], got["LD_PRELOAD"], got["VK_INSTANCE_LAYERS"]),
                         ("", "", ""))
        return "plain"

    def test_wrapper_routes(self):
        """GPU or plain: no CPU route, and the system colour scheme does not matter"""
        self.enable()
        self.apply()
        self.assertEqual(self.wrapped(), "gpu")
        self.assertEqual(self.wrapped(gpu=False), "plain")
        self.assertEqual(self.wrapped(env={"APPGLASS_VECTORCRAFT": "off"}), "plain")
        for rel in ("vk/appglass-vkprobe", "vk/appglass-vk.json", "vk/libappglass-vk.so",
                    "appglass-ck.so"):
            self.apply()
            self.assertEqual(self.wrapped(rm=(L + rel,)), "plain", rel)
        w = self.w.sb.read(self.w.user(self.WRAPPER))
        self.assertNotIn("WGPU_BACKEND=gl", w)
        self.assertNotIn("gsettings", w)

    def test_route(self):
        from appglass import adapters
        from appglass.core import discover
        rec = {"key": self.KEY, "toolkit": "egui", "names": [self.KEY]}
        r = adapters.resolve(rec, discover())
        self.assertEqual((r["adapter"], r["tier"], r["family"], r["state"]),
                         ("ck-shim", "forced", "vectorcraft", "waiting"))


if __name__ == "__main__":
    unittest.main()
