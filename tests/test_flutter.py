"""The generic Flutter route (families/flutter.py): any Flutter app (host or
flatpak) is routed by toolkit to the colour-key shim, waits for its check
(an injected preload), and the check learns its colour keys from a plain
shot first (verify.run_harness, LEARN_KEYS). LocalSend keeps its family;
the other ck-shim toolkits (iced: COSMIC apps, egui on OpenGL...) keep the
fallback look; egui on wgpu has its own generic family (test_egui.py)."""

import os
import subprocess
import tempfile
import unittest
import unittest.mock

from fixtures.sandbox import Sandbox  # noqa: F401  (sets sys.path)
from fixtures.apps import _w
from appglass import adapters, core, detect, verify
from appglass.families import flutter

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WRAPPER = os.path.join(REPO, "shims", "ck-shim", "appglass-flutter")


def rec(**kw):
    r = {"key": "com.example.FlutterThing", "names": ["com.example.FlutterThing"],
         "toolkit": "flutter", "evidence": ["links libflutter_linux_gtk.so -> flutter"],
         "fp": "f1", "classes": {}, "flatpak": None, "user_only": False,
         "desktop_id": "com.example.FlutterThing.desktop"}
    r.update(kw)
    return r


class Accepts(unittest.TestCase):
    def test_host_and_flatpak(self):
        self.assertIsNone(flutter.accepts(rec()))
        self.assertIsNone(flutter.accepts(rec(flatpak={"installation": "system"})))

    def test_refusals(self):
        self.assertIn("not a Flutter app (iced)", flutter.accepts(rec(toolkit="iced")))
        self.assertIn("launcher of yours", flutter.accepts(rec(user_only=True)))
        with tempfile.TemporaryDirectory() as d:
            sh = os.path.join(d, "thing")
            _w(sh, "#!/bin/sh\nexec /opt/thing/bin \"$@\"\n", 0o755)
            self.assertIn("launcher is a script", flutter.accepts(rec(exec=sh)))
            p = os.path.join(d, "x.desktop")
            _w(p, "[Desktop Entry]\nType=Application\nName=X\nExec=env GDK_BACKEND=x11 thing\n")
            self.assertIn("runs env", flutter.accepts(rec(path=p)))

    def test_resolve_by_toolkit(self):
        fams = core.discover()
        r = adapters.resolve(rec(), fams)
        self.assertEqual((r["adapter"], r["family"], r["state"], r["generic"]),
                         ("ck-shim", "flutter", "waiting", True))
        on = {"apps": {"com.example.FlutterThing": {"enabled": True}}}
        self.assertEqual(adapters.resolve(rec(), fams, on)["state"], "glass")

    def test_localsend_keeps_its_family(self):
        r = adapters.resolve(rec(key="org.localsend.localsend_app",
                                 names=["org.localsend.localsend_app"]), core.discover())
        self.assertEqual((r["adapter"], r["family"]), ("ck-shim", "localsend"))

    def test_other_ck_toolkits_keep_the_fallback(self):
        r = adapters.resolve(rec(toolkit="iced", evidence=["flatpak base x -> iced"]),
                             core.discover())
        self.assertEqual((r["family"], r["effective"], r["state"]), (None, "fallback", "opaque"))
        self.assertIn("not a Flutter app", r["reason"])


class Cosmic(unittest.TestCase):
    def test_cosmic_base_app_is_iced(self):
        p = detect.Probe(core.Env({"HOME": "/nonexistent"}))
        p.flatpak({"base": "app/com.system76.Cosmic.BaseApp/x86_64/stable",
                   "runtime": "org.freedesktop.Platform/x86_64/26.08"})
        self.assertEqual(p.best(), "iced")


class LearnKeys(unittest.TestCase):
    """verify.run_harness: no keys yet, a plain session's shot gives them,
    then the session with them is judged."""

    def setUp(self):
        self.sb = Sandbox()
        self.app = core.App(self.sb.env, quiet=True)
        self.rec = rec()
        self.calls = []

    def tearDown(self):
        self.sb.cleanup()

    def run_h(self, results):
        def fake(app, r, level, learn):
            self.calls.append(learn)
            return dict(results.pop(0))
        with unittest.mock.patch.object(verify, "_harness", fake), \
                unittest.mock.patch.object(verify, "route_of", lambda a, r: {"family": "flutter"}):
            return verify.run_harness(self.app, self.rec, 0.6)

    def keys_path(self):
        return verify.keys_file(self.app.env, self.rec["key"], "f1", self.app.palette.mode)

    def test_learns_then_judges(self):
        learned = [{"rgb": "0e1513", "role": "content", "share": 0.7}]
        res = self.run_h([{"result": "fail", "learned": learned}, {"result": "pass"}])
        self.assertEqual(res, {"result": "pass"})
        self.assertEqual(self.calls, [True, False])
        self.assertEqual(self.sb.json(self.keys_path()),
                         {"keys": [["0e1513", "content"]], "source": "learned"})

    def test_keys_there_no_learning(self):
        os.makedirs(os.path.dirname(self.keys_path()))
        _w(self.keys_path(), '{"keys": [["0e1513", "content"]]}')
        self.assertEqual(self.run_h([{"result": "pass"}]), {"result": "pass"})
        self.assertEqual(self.calls, [False])

    def test_nothing_to_key_fails(self):
        res = self.run_h([{"result": "fail", "learned": []}])
        self.assertEqual(res["result"], "fail")
        self.assertIn("no flat background", res["reason"])
        self.assertFalse(os.path.exists(self.keys_path()))

    def test_no_window_is_no_verdict(self):
        res = self.run_h([{"result": "unverifiable", "reason": "no window within 10 s"}])
        self.assertEqual(res["result"], "unverifiable")
        self.assertEqual(self.calls, [True])


class Wrapper(unittest.TestCase):
    """The launch wrapper: plain with no shim, no keys or a plain marker;
    the preload on the host binary, or through flatpak run for that run."""

    def setUp(self):
        self.sb = Sandbox()
        self.home = self.sb.home
        self.lib = os.path.join(self.home, ".local/lib/appglass/flutter")
        os.makedirs(self.lib)
        self.keys = self.sb.path("keys")
        _w(self.keys, "#!/bin/sh\n[ \"$1\" = keys ] && [ -n \"$KEYS\" ] && echo \"$KEYS\"\n"
                      "[ \"$1\" = keys ] && [ -n \"$KEYS\" ]\n", 0o755)
        self.w = self.sb.path("appglass-flutter")
        with open(WRAPPER) as f:
            _w(self.w, f.read().replace("@APPGLASS@", self.keys), 0o755)
        self.app = self.sb.path("app")
        _w(self.app, "#!/bin/sh\nprintf '%s|' \"$@\"; printf '%s|%s' \"${LD_PRELOAD:-none}\" "
                     "\"${APPGLASS_KEYS:-none}\"\n", 0o755)

    def tearDown(self):
        self.sb.cleanup()

    def run_w(self, *argv, keys=""):
        env = {"PATH": "/usr/bin:/bin", "HOME": self.home, "KEYS": keys,
               "XDG_STATE_HOME": os.path.join(self.home, "st")}
        return subprocess.run(["sh", self.w] + list(argv), env=env, capture_output=True,
                              text=True, timeout=30)

    def test_usage(self):
        self.assertEqual(self.run_w("k").returncode, 2)

    def test_no_shim_plain(self):
        self.assertEqual(self.run_w("k", self.app, "a b", keys="aaaaaa:0.6").stdout,
                         "a b|none|none")

    def test_no_keys_plain(self):
        _w(os.path.join(self.lib, "appglass-ck.so"), "x", 0o644)
        self.assertEqual(self.run_w("k", self.app, "x").stdout, "x|none|none")

    def test_plain_marker(self):
        _w(os.path.join(self.lib, "appglass-ck.so"), "x", 0o644)
        _w(os.path.join(self.home, "st/appglass/plain/k"), "", 0o644)
        self.assertEqual(self.run_w("k", self.app, "x", keys="aaaaaa:0.6").stdout,
                         "x|none|none")

    def test_glass_preload(self):
        so = os.path.join(self.lib, "appglass-ck.so")
        _w(so, "x", 0o644)
        self.assertEqual(self.run_w("k", self.app, "x", keys="aaaaaa:0.6").stdout,
                         "x|%s|aaaaaa:0.6" % so)

    def test_flatpak_gets_the_preload_for_that_run(self):
        _w(os.path.join(self.lib, "appglass-ck.so"), "x", 0o644)
        fp = self.sb.path("bin", "flatpak")
        _w(fp, "#!/bin/sh\nprintf '%s|' \"$@\"\n", 0o755)
        r = self.run_w("k", fp, "run", "--command=thing", "com.example.F", "@@u", "f", "@@",
                       keys="aaaaaa:0.6")
        self.assertEqual(r.stdout, "run|--filesystem=%s:ro|--env=LD_PRELOAD=%s/appglass-ck.so|"
                                   "--env=APPGLASS_KEYS=aaaaaa:0.6|--env=APPGLASS_SCRUB=|"
                                   "--command=thing|com.example.F|@@u|f|@@|"
                         % (self.lib, self.lib))


if __name__ == "__main__":
    unittest.main()
