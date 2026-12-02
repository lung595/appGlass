"""A shim that cannot be built (no compiler, no Qt headers): its reason names
the packages, `appglass deps --install` gets them through pkexec, its check
is unverifiable (not a fail) and runs again once the tools are there. The
Jellyfin shim comes prebuilt from the release when a pin fits its runtime."""

import hashlib
import json
import os
import shutil
import unittest
import unittest.mock

from fixtures.sandbox import fixture
from fixtures.shimworld import ShimWorld
from appglass import core, engine, shims, verify

KEY = "org.jellyfin.JellyfinDesktop"
SO = ".local/lib/appglass/jellyfin/libjfglass.so"


class BuildNeeds(unittest.TestCase):
    def setUp(self):
        self.w = ShimWorld()
        self.runtime("6.10")
        with open(fixture("launchers/" + KEY + ".desktop")) as f:
            self.w.launcher(KEY + ".desktop", f.read(), flatpak=True)
        p = os.path.join(self.w.sb.config, "appglass", "settings.json")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            json.dump({"apps": {KEY: {"enabled": True}}}, f)

    def tearDown(self):
        self.w.cleanup()

    def runtime(self, v):
        meta = self.w.sb.path("flatpak", "app", KEY, "current", "active", "metadata")
        os.makedirs(os.path.dirname(meta), exist_ok=True)
        with open(meta, "w") as f:
            f.write("[Application]\nname=%s\nruntime=org.kde.Platform/x86_64/%s\n" % (KEY, v))

    def no_compiler(self):
        for t in ("g++", "gcc"):
            os.remove(os.path.join(self.w.tc.dir, t))

    def run_(self, *argv):
        return self.w.run(*argv)

    def test_the_reason_names_the_packages(self):
        self.no_compiler()
        self.w.exe("dnf")
        code, out, err = self.run_("apply", "--only", "jellyfin")
        self.assertIn("jellyfin: skipped: cannot build libjfglass.so: g++ missing "
                      "(install gcc-c++)", err)
        code, out, err = self.run_("deps")
        self.assertEqual(code, 0, err)
        self.assertIn("deps: g++ missing (for jellyfin)", out + err)
        self.assertIn("deps: pkexec dnf install -y gcc-c++", out + err)
        code, out, err = self.run_("status", "--json")
        self.assertEqual(json.loads(out)["needs"], {
            "missing": ["cxx"], "packages": ["gcc-c++"], "waiting": ["jellyfin"],
            "install": ["pkexec", "dnf", "install", "-y", "gcc-c++"]})

    def test_deps_install_runs_pkexec(self):
        self.no_compiler()
        self.w.exe("dnf")
        log = self.w.sb.path("pkexec.log")
        # the fake install puts the compiler back
        self.w.exe("pkexec", "#!/bin/sh\necho \"$@\" > %s\n%s %s/libexec/moc %s/g++\n"
                   % (log, shutil.which("cp"), self.w.tc.dir, self.w.tc.dir))
        self.run_("apply", "--only", "jellyfin")
        code, out, err = self.run_("deps", "--install")
        self.assertEqual(code, 0, err)
        with open(log) as f:
            self.assertEqual(f.read().split(), ["dnf", "install", "-y", "gcc-c++"])
        code, out, err = self.run_("deps")
        self.assertIn("deps: nothing missing", out + err)

    def test_no_package_manager(self):
        self.no_compiler()
        self.run_("apply", "--only", "jellyfin")
        code, out, err = self.run_("deps", "--install")
        self.assertEqual(code, 1)
        self.assertIn("no known package manager", out + err)

    # --- the check

    def test_check_unverifiable_then_queued_once_the_tools_are_back(self):
        self.no_compiler()
        app = core.App(self.w.sb.env, quiet=True)
        with self.assertRaises(shims.MissingTools):
            verify.candidate(app, "jellyfin", KEY)
        rec = engine.record_for(app, KEY)
        st = engine.store(app)
        # a fail an older check gave the plain app (the shim was never built)
        st.app(KEY)["verify"] = {"fp": rec["fp"], "result": "fail", "route": 1,
                                 "reason": "the window is opaque (no glass)", "at": "x"}
        st.set_plain(KEY, rec["fp"], "check failed: the window is opaque (no glass)")
        st.save()
        self.assertTrue(engine.retry(app, st.get(KEY)["verify"], rec["fp"]),
                        "a fail of an older route version is checked again")
        res = {"result": "unverifiable", "reason": "cannot build libjfglass.so: g++ missing",
               "needs": ["cxx"]}
        verify.record(app, KEY, rec, {"injected": True, "family": "jellyfin"}, res)
        v = engine.store(app).get(KEY)["verify"]
        self.assertEqual((v["result"], v["needs"]), ("unverifiable", ["cxx"]))
        self.assertNotIn("plain", engine.store(app).get(KEY))
        self.assertFalse(engine.retry(app, v, rec["fp"]), "tools still missing, same day")
        self.assertTrue(engine.retry(app, dict(v, at="2000-01-01 00:00"), rec["fp"]),
                        "a day later: again (a prebuilt download)")
        shutil.copy(os.path.join(self.w.tc.dir, "libexec", "moc"),
                    os.path.join(self.w.tc.dir, "g++"))
        self.assertTrue(engine.retry(app, v, rec["fp"]), "the tools are back")
        self.assertFalse(engine.retry(app, dict(v, result="fail", route=engine.ROUTE_VERSION),
                                      rec["fp"]), "a fail of this version stands")

    # --- prebuilt

    def pin(self, data):
        d = self.w.sb.path("release")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "jf.so"), "wb") as f:
            f.write(data)
        self.w.sb.env["APPGLASS_PREBUILT_URL"] = "file://" + d + "/%(file)s"
        return {"file": "jf.so", "sha256": hashlib.sha256(b"PREBUILT").hexdigest(),
                "tag": "v0"}

    def test_prebuilt_needs_no_compiler(self):
        self.no_compiler()
        pin = self.pin(b"PREBUILT")
        with unittest.mock.patch.object(shims, "prebuilt_pin", lambda *a: pin):
            code, out, err = self.run_("apply", "--only", "jellyfin")
            self.assertNotIn("skipped", err)
            self.assertEqual(self.w.sb.readb(self.w.user(SO)), b"PREBUILT")
            # from the cache once downloaded
            os.remove(self.w.sb.path("release", "jf.so"))
            os.remove(self.w.user(SO))
            code, out, err = self.run_("apply", "--only", "jellyfin")
            self.assertEqual(self.w.sb.readb(self.w.user(SO)), b"PREBUILT")
        self.assertEqual(self.w.tc.builds(), [])

    def test_prebuilt_with_wrong_bytes_is_refused(self):
        pin = self.pin(b"SOMETHING ELSE")
        with unittest.mock.patch.object(shims, "prebuilt_pin", lambda *a: pin):
            code, out, err = self.run_("apply", "--only", "jellyfin")
            self.assertEqual(len(self.w.tc.builds()), 1, "built here instead")
            self.assertTrue(self.w.sb.readb(self.w.user(SO)).startswith(b"FAKE-BUILD"))
            os.remove(self.w.user(SO))
            self.no_compiler()
            code, out, err = self.run_("apply", "--only", "jellyfin")
        self.assertIn("the prebuilt one: jf.so does not match its pinned sha256", err)

    def test_no_download_in_a_sandbox(self):
        env = core.Env(self.w.sb.env)
        with self.assertRaises(shims.Unavailable):
            shims.fetch(env, {"file": "x", "sha256": "0" * 64, "tag": "v0"})

    def test_the_pin_is_for_this_source(self):
        """prebuilt.json pins a build of the jfglass.cpp in the repo: a change
        to it needs a new prebuilt (shims/qtquick-shim/build-prebuilt.sh)."""
        src = {"jfglass.cpp": shims.source("qtquick-shim", "jfglass.cpp")}
        pin = shims.prebuilt_pin("qtquick-shim", "org.kde.Platform/x86_64/6.11", src)
        self.assertIsNotNone(pin, "prebuilt.json is not for this jfglass.cpp")
        self.assertRegex(pin["sha256"], r"^[0-9a-f]{64}$")
        self.assertIsNone(shims.prebuilt_pin("qtquick-shim", "org.kde.Platform/x86_64/6.10", src))


if __name__ == "__main__":
    unittest.main()
