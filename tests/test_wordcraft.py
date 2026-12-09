"""WordCraft (family wordcraft): VectorCraft's route (ArtCraft's GPU layer) with
its own keys and names, the system colour scheme picking the keys (dark by hand,
light learned by the check), and no CPU route (it starts plain without a Vulkan
GPU)."""

import os
import re
import shutil
import subprocess
import tempfile
import unittest
import unittest.mock

from fixtures.shimcase import ShimCase

L = ".local/lib/appglass/wordcraft/"


class WordCraft(ShimCase, unittest.TestCase):
    FAMILY = "wordcraft"
    KEY = "ai.storyteller.wordcraft"
    BINS = ("wordcraft",)
    SYSTEM = "ai.storyteller.wordcraft.desktop"
    LAUNCHER = ".local/share/applications/ai.storyteller.wordcraft.desktop"
    FILES = {L + "appglass-ck.so": 0o755, L + "appglass-ck.c": 0o644,
             L + "vk/libappglass-vk.so": 0o755, L + "vk/appglass-vk.json": 0o644,
             L + "vk/appglass-vkprobe": 0o755, ".local/bin/appglass-wordcraft": 0o755}
    BUILDS = 3            # the colour-key shim, the Vulkan layer and its device probe
    REBUILDS = 1
    WRAPPER = ".local/bin/appglass-wordcraft"

    def test_launcher_keeps_its_arguments(self):
        self.enable()
        self.apply()
        text = self.w.sb.read(self.w.user(self.LAUNCHER))
        self.assertEqual(re.findall(r"(?m)^Exec=(.*)$", text),
                         [self.w.user(".local/bin/appglass-wordcraft") + " %F"])

    def wrapped(self, env=(), gpu=True, rm=()):
        """the installed wrapper around a stub WordCraft, the probe answering as on a host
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
        stubs = os.path.join(d, "stubs")
        os.makedirs(stubs)
        with open(os.path.join(stubs, "gsettings"), "w") as f:
            f.write("#!/bin/sh\n[ -n \"${SCHEME-default}\" ] || exit 1\n"
                    "echo \"'${SCHEME:-default}'\"\n")
        os.chmod(os.path.join(stubs, "gsettings"), 0o755)
        e = {"PATH": stubs + ":/usr/bin:/bin", "HOME": self.w.sb.home,
             "XDG_CACHE_HOME": os.path.join(d, "cache"), "OUT": os.path.join(d, "out")}
        e.update(env)
        if e.get("DMS_MODE"):
            os.makedirs(os.path.join(d, "cache", "dms"), exist_ok=True)
            with open(os.path.join(d, "cache", "dms", "dms-colors.json"), "w") as f:
                f.write('{"mode": "%s"}' % e.pop("DMS_MODE"))
        r = subprocess.run(["sh", w, "a.docx"], env=e, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(os.path.join(d, "out")) as f:
            got = dict(l.split("=", 1) for l in f.read().splitlines())
        self.assertEqual(got["ARGS"], "a.docx")
        if got["WGPU_BACKEND"] == "vulkan":
            self.assertEqual(got["VK_INSTANCE_LAYERS"], "VK_LAYER_APPGLASS_glass")
            self.assertIn(L + "appglass-ck.so", got["LD_PRELOAD"])
            self.assertTrue(got["APPGLASS_KEYS"].startswith("141414:"), got["APPGLASS_KEYS"])
            return "gpu"
        self.assertEqual((got["APPGLASS_KEYS"], got["LD_PRELOAD"], got["VK_INSTANCE_LAYERS"]),
                         ("", "", ""))
        return "plain"

    def test_wrapper_routes(self):
        """GPU or plain: no CPU route, and plain in a light scheme (dark keys only)"""
        self.enable()
        self.apply()
        self.assertEqual(self.wrapped(), "gpu")
        self.assertEqual(self.wrapped(gpu=False), "plain")
        self.assertEqual(self.wrapped(env={"APPGLASS_WORDCRAFT": "off"}), "plain")
        self.assertEqual(self.wrapped(env={"SCHEME": "prefer-light"}), "plain")
        self.assertEqual(self.wrapped(env={"SCHEME": "prefer-dark"}), "gpu")
        if shutil.which("jq"):
            # no scheme from gsettings: the DMS mode
            for mode, route in (("light", "plain"), ("dark", "gpu")):
                self.assertEqual(self.wrapped(env={"SCHEME": "", "DMS_MODE": mode}), route, mode)
        for rel in ("vk/appglass-vkprobe", "vk/appglass-vk.json", "vk/libappglass-vk.so",
                    "appglass-ck.so"):
            self.apply()
            self.assertEqual(self.wrapped(rm=(L + rel,)), "plain", rel)
        w = self.w.sb.read(self.w.user(self.WRAPPER))
        self.assertNotIn("WGPU_BACKEND=gl", w)

    def test_learns_only_the_scheme_with_no_hand_keys(self):
        """dark: the hand keys (no learning); light: learned by the check"""
        from appglass import core, verify
        for light, want in ((False, [False]), (True, [True, False])):
            if light:
                self.w.sb.seed_dms(light=True)
            app = core.App(self.w.sb.env, quiet=True)
            calls, results = [], [{"result": "fail", "learned": [{"rgb": "f3f3f3",
                                                                   "role": "content"}]},
                                  {"result": "pass"}]

            def fake(a, r, level, learn):
                calls.append(learn)
                return dict(results.pop(0) if learn else results.pop())
            with unittest.mock.patch.object(verify, "_harness", fake), \
                    unittest.mock.patch.object(verify, "route_of",
                                               lambda a, r: {"family": "wordcraft"}):
                self.assertEqual(verify.run_harness(app, {"key": self.KEY, "fp": "f1"}, 0.6),
                                 {"result": "pass"})
            self.assertEqual(calls, want, app.palette.mode)

    def test_route(self):
        from appglass import adapters
        from appglass.core import discover
        rec = {"key": self.KEY, "toolkit": "egui", "names": [self.KEY]}
        r = adapters.resolve(rec, discover())
        self.assertEqual((r["adapter"], r["tier"], r["family"], r["state"]),
                         ("ck-shim", "forced", "wordcraft", "waiting"))


if __name__ == "__main__":
    unittest.main()
