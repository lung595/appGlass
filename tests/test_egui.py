"""The generic egui route (families/egui.py): any host egui app drawn with
wgpu is routed by toolkit to ArtCraft's Vulkan colour-key layer, waits for
its check (an injected preload), and the check learns its colour keys from a
plain shot first (LEARN_KEYS, as the generic Flutter route). ArtCraft,
VectorCraft and WordCraft keep their families; egui on OpenGL (glow) and
flatpaks keep the fallback look."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
import unittest.mock

from fixtures.sandbox import Sandbox  # noqa: F401  (sets sys.path)
from fixtures.apps import _w
from fixtures.shimworld import ShimWorld
from appglass import adapters, core, shims, verify
from appglass.core import Conflict
from appglass.families import egui

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WRAPPER = os.path.join(REPO, "shims", "ck-shim", "appglass-egui")


class Accepts(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="appglass-egui-")
        self.wgpu = os.path.join(self.d, "thing")
        _w(self.wgpu, b"\x7fELF..../egui-0.31.0/src..wgpu-hal-30.0.1/src/vulkan".decode("latin-1"),
           0o755)
        self.glow = os.path.join(self.d, "glowthing")
        _w(self.glow, "\x7fELF..../egui-0.31.0/src..glow-0.17.0/src", 0o755)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.d, True)

    def rec(self, **kw):
        r = {"key": "com.example.EguiThing", "names": ["com.example.EguiThing"],
             "toolkit": "egui", "evidence": ["static marker '/egui-0' (egui crate)"],
             "fp": "f1", "classes": {}, "flatpak": None, "user_only": False,
             "exec": self.wgpu, "desktop_id": "com.example.EguiThing.desktop"}
        r.update(kw)
        return r

    def test_wgpu_host_app(self):
        self.assertIsNone(egui.accepts(self.rec()))

    def test_refusals(self):
        self.assertIn("glow", egui.accepts(self.rec(exec=self.glow)))
        self.assertIn("flatpak", egui.accepts(self.rec(flatpak={"installation": "system"})))
        self.assertIn("launcher of yours", egui.accepts(self.rec(user_only=True)))
        self.assertIn("not found", egui.accepts(self.rec(exec=os.path.join(self.d, "none"))))
        sh = os.path.join(self.d, "script")
        _w(sh, "#!/bin/sh\nexec /opt/thing \"$@\"\n", 0o755)
        self.assertIn("launcher is a script", egui.accepts(self.rec(exec=sh)))
        p = os.path.join(self.d, "x.desktop")
        _w(p, "[Desktop Entry]\nType=Application\nName=X\nExec=env FOO=1 thing\n")
        self.assertIn("runs env", egui.accepts(self.rec(path=p)))

    def test_resolve_by_toolkit(self):
        fams = core.discover()
        r = adapters.resolve(self.rec(), fams)
        self.assertEqual((r["adapter"], r["family"], r["state"], r["generic"]),
                         ("ck-shim", "egui", "waiting", True))
        self.assertIn("ck-shim", adapters.routes(self.rec(), fams))
        on = {"apps": {"com.example.EguiThing": {"enabled": True}}}
        self.assertEqual(adapters.resolve(self.rec(), fams, on)["state"], "glass")

    def test_glow_keeps_the_fallback(self):
        r = adapters.resolve(self.rec(exec=self.glow), core.discover())
        self.assertEqual((r["family"], r["effective"], r["state"]), (None, "fallback", "opaque"))
        self.assertIn("glow", r["reason"])

    def test_a_refused_app_is_offered_no_ck_shim(self):
        self.assertNotIn("ck-shim", adapters.routes(self.rec(exec=self.glow), core.discover()))

    def test_named_families_keep_theirs(self):
        fams = core.discover()
        for key, fam in (("ai.storyteller.wordcraft", "wordcraft"),
                         ("ai.storyteller.vectorcraft", "vectorcraft")):
            r = adapters.resolve(self.rec(key=key, names=[key]), fams)
            self.assertEqual((r["adapter"], r["family"], r["generic"]), ("ck-shim", fam, False))

    def test_flutter_and_iced_unchanged(self):
        fams = core.discover()
        r = adapters.resolve(self.rec(toolkit="flutter"), fams)
        self.assertEqual(r["family"], "flutter")
        r = adapters.resolve(self.rec(toolkit="iced"), fams)
        self.assertEqual((r["family"], r["effective"]), (None, "fallback"))
        self.assertIn("not a Flutter app", r["reason"])


class Apply(unittest.TestCase):
    """apply on a host egui app on wgpu switched on: the shim, the layer and the
    wrapper in lib/egui, the launcher through the wrapper; remove takes them out.
    No Vulkan headers is a build need, never a family that checks the plain app."""

    def setUp(self):
        self.w = ShimWorld()
        self.w.exe("eguithing", "\x7fELF..../egui-0.31.0/src..wgpu-hal-30.0.1/src/vulkan\n")
        self.w.launcher("com.example.EguiThing.desktop", "[Desktop Entry]\nType=Application\n"
                        "Name=Egui Thing\nExec=eguithing %F\n")
        p = os.path.join(self.w.sb.config, "appglass", "settings.json")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            json.dump({"apps": {"com.example.EguiThing": {"enabled": True}}}, f)

    def tearDown(self):
        self.w.cleanup()

    def test_apply_and_remove(self):
        code, out, err = self.w.run("apply", "--only", "egui")
        self.assertEqual(code, 0, err)
        launcher = self.w.user(".local/share/applications/com.example.EguiThing.desktop")
        with open(launcher) as f:
            self.assertIn("Exec=%s com.example.EguiThing eguithing %%F\n"
                          % self.w.user(".local/bin/appglass-egui"), f.read())
        for rel in ("appglass-ck.so", "vk/libappglass-vk.so", "vk/appglass-vk.json",
                    "vk/appglass-vkprobe"):
            self.assertTrue(os.path.isfile(self.w.user(".local/lib/appglass/egui", rel)), rel)
        code, out, err = self.w.run("remove", "--only", "egui")
        self.assertEqual(code, 0, err)
        self.assertFalse(os.path.exists(launcher))
        self.assertFalse(os.path.exists(self.w.user(".local/bin/appglass-egui")))

    def test_no_vulkan_headers_is_a_build_need(self):
        boom = Conflict("building libappglass-vk.so failed: appglass-vk.c:23: fatal error: "
                        "vulkan/vk_layer.h: No such file or directory")
        with unittest.mock.patch.object(egui.shims, "c_shim", return_value="so"), \
                unittest.mock.patch.object(egui.shims, "copy", return_value=[]), \
                unittest.mock.patch.object(egui.artcraft, "layer", side_effect=boom):
            with unittest.mock.patch.object(egui.shims, "missing", return_value=["vulkan"]):
                with self.assertRaises(shims.MissingTools) as cm:
                    egui.apply(unittest.mock.Mock())
                self.assertEqual(cm.exception.needs, ["vulkan"])
            # the headers there: another build failure stays a plain conflict
            with unittest.mock.patch.object(egui.shims, "missing", return_value=[]):
                with self.assertRaises(Conflict) as cm:
                    egui.apply(unittest.mock.Mock())
                self.assertNotIsInstance(cm.exception, shims.MissingTools)

    def test_the_vulkan_need_is_the_header(self):
        """A vulkan.pc (Arch's loader) is not the headers the layer includes."""
        with tempfile.TemporaryDirectory() as d:
            with unittest.mock.patch.object(shims, "INCLUDE_DIRS", (d,)):
                env = core.Env(dict(self.w.sb.env))
                self.assertEqual(shims.missing(env, ["vulkan"]), ["vulkan"])
                _w(os.path.join(d, "vulkan", "vk_layer.h"), "", 0o644)
                self.assertEqual(shims.missing(env, ["vulkan"]), [])


class LearnKeys(unittest.TestCase):
    """The hidden check learns the keys of an egui app first, as for Flutter."""

    def setUp(self):
        self.sb = Sandbox()
        self.app = core.App(self.sb.env, quiet=True)
        self.calls = []

    def tearDown(self):
        self.sb.cleanup()

    def test_learns_then_judges(self):
        results = [{"result": "fail", "learned": [{"rgb": "1e1e1e", "role": "content"}]},
                   {"result": "pass"}]

        def fake(app, r, level, learn):
            self.calls.append(learn)
            return dict(results.pop(0))
        rec = {"key": "com.example.EguiThing", "fp": "f1"}
        with unittest.mock.patch.object(verify, "_harness", fake), \
                unittest.mock.patch.object(verify, "route_of", lambda a, r: {"family": "egui"}):
            self.assertEqual(verify.run_harness(self.app, rec, 0.6), {"result": "pass"})
        self.assertEqual(self.calls, [True, False])


class Wrapper(unittest.TestCase):
    """The launch wrapper: plain with no shim, no layer, no probe, no GPU, no keys
    for the scheme in use or a plain marker; else Vulkan, the layer, the keys of
    that scheme and the shim."""

    def setUp(self):
        self.sb = Sandbox()
        self.home = self.sb.home
        self.lib = os.path.join(self.home, ".local/lib/appglass/egui")
        self.files()
        # the keys stub answers for the mode it is asked (appglass keys <key> <mode>)
        self.keys = self.sb.path("keys")
        _w(self.keys, "#!/bin/sh\n[ \"$1\" = keys ] && [ -n \"$KEYS\" ] && echo \"$KEYS-$3\"\n"
                      "[ \"$1\" = keys ] && [ -n \"$KEYS\" ]\n", 0o755)
        self.stubs = self.sb.path("stubs")
        _w(os.path.join(self.stubs, "gsettings"), "#!/bin/sh\necho \"'$SCHEME'\"\n", 0o755)
        self.w = self.sb.path("appglass-egui")
        with open(WRAPPER) as f:
            _w(self.w, f.read().replace("@APPGLASS@", self.keys), 0o755)
        self.app = self.sb.path("app")
        _w(self.app, "#!/bin/sh\nprintf '%s|' \"$@\"; printf '%s|%s|%s|%s' \"${WGPU_BACKEND:-none}\" "
                     "\"${VK_INSTANCE_LAYERS:-none}\" \"${APPGLASS_KEYS:-none}\" "
                     "\"${LD_PRELOAD:-none}\"\n", 0o755)

    def tearDown(self):
        self.sb.cleanup()

    def files(self):
        for rel in ("appglass-ck.so", "vk/libappglass-vk.so", "vk/appglass-vk.json"):
            _w(os.path.join(self.lib, rel), "x", 0o644)
        self.probe(gpu=True)

    def probe(self, gpu):
        _w(os.path.join(self.lib, "vk/appglass-vkprobe"),
           "#!/bin/sh\n%s\n" % ("echo 'gpu Fake'" if gpu else "echo 'cpu llvmpipe'; exit 1"), 0o755)

    def run_w(self, *argv, keys="aaaaaa:0.6", scheme="default"):
        env = {"PATH": self.stubs + ":/usr/bin:/bin", "HOME": self.home, "KEYS": keys,
               "SCHEME": scheme, "XDG_STATE_HOME": os.path.join(self.home, "st"),
               "XDG_CACHE_HOME": os.path.join(self.home, "cache")}
        r = subprocess.run(["sh", self.w] + list(argv), env=env, capture_output=True,
                           text=True, timeout=30)
        return r.stdout if r.returncode == 0 else r.returncode

    def test_usage(self):
        self.assertEqual(self.run_w("k"), 2)

    def test_glass(self):
        self.assertEqual(self.run_w("k", self.app, "a b"),
                         "a b|vulkan|VK_LAYER_APPGLASS_glass|aaaaaa:0.6-dark|%s/appglass-ck.so"
                         % self.lib)

    def test_the_scheme_picks_the_keys(self):
        self.assertTrue(self.run_w("k", self.app, scheme="prefer-light").endswith(
            "|aaaaaa:0.6-light|%s/appglass-ck.so" % self.lib))
        # no scheme from gsettings: the DMS mode (jq)
        _w(os.path.join(self.stubs, "gsettings"), "#!/bin/sh\nexit 1\n", 0o755)
        _w(os.path.join(self.home, "cache/dms/dms-colors.json"), '{"mode": "light"}', 0o644)
        if shutil.which("jq"):
            self.assertIn("|aaaaaa:0.6-light|", self.run_w("k", self.app))

    def test_plain(self):
        plain = "x|none|none|none|none"
        self.assertEqual(self.run_w("k", self.app, "x", keys=""), plain)
        _w(os.path.join(self.home, "st/appglass/plain/k"), "", 0o644)
        self.assertEqual(self.run_w("k", self.app, "x"), plain)
        os.remove(os.path.join(self.home, "st/appglass/plain/k"))
        self.probe(gpu=False)
        self.assertEqual(self.run_w("k", self.app, "x"), plain)
        for rel in ("appglass-ck.so", "vk/libappglass-vk.so", "vk/appglass-vk.json",
                    "vk/appglass-vkprobe"):
            self.files()
            os.remove(os.path.join(self.lib, rel))
            self.assertEqual(self.run_w("k", self.app, "x"), plain, rel)


if __name__ == "__main__":
    unittest.main()
