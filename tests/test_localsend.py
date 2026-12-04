import os
import re
import unittest

from fixtures.shimcase import ShimCase

L = ".local/lib/appglass/localsend/"


class LocalSend(ShimCase, unittest.TestCase):
    FAMILY = "localsend"
    KEY = "org.localsend.localsend_app"
    FLATPAK = KEY
    SYSTEM = "org.localsend.localsend_app.desktop"
    LAUNCHER = ".local/share/applications/org.localsend.localsend_app.desktop"
    FILES = {L + "appglass-ck.so": 0o755, L + "appglass-ck.c": 0o644,
             ".local/bin/appglass-localsend": 0o755}
    BUILDS = 1

    def test_launcher_keeps_file_args(self):
        self.enable()
        self.apply()
        text = self.w.sb.read(self.w.user(self.LAUNCHER))
        self.assertEqual(re.findall(r"(?m)^Exec=(.*)$", text),
                         [self.w.user(".local/bin/appglass-localsend") + " %U"])

    def test_other_ck_shim_apps_not_listed(self):
        from appglass import adapters
        from appglass.core import discover
        rec = {"key": "org.example.Iced", "toolkit": "iced", "names": ["org.example.Iced"]}
        r = adapters.resolve(rec, discover())
        self.assertEqual(r["adapter"], "ck-shim")
        self.assertIsNone(r["family"])
        self.assertEqual(r["effective"], "fallback")


class LocalSendHost(ShimCase, unittest.TestCase):
    """The host package (Fedora's localsend_app rpm, no flatpak): installed,
    and its launcher starts the wrapper with the file arguments."""
    FAMILY = "localsend"
    KEY = "org.localsend.localsend_app"
    SYSTEM = "org.localsend.localsend_app.host.desktop"
    LAUNCHER = ".local/share/applications/org.localsend.localsend_app.desktop"
    FILES = LocalSend.FILES
    BINS = ("localsend_app",)
    BUILDS = 1

    def setUp(self):
        super().setUp()
        os.remove(self.w.launcher(self.SYSTEM, ""))
        self.w.launcher("org.localsend.localsend_app.desktop", self.system)
        self.before = self.w.sb.tree_hash()

    def test_launcher_keeps_file_args(self):
        self.enable()
        self.apply()
        text = self.w.sb.read(self.w.user(self.LAUNCHER))
        self.assertEqual(re.findall(r"(?m)^Exec=(.*)$", text),
                         [self.w.user(".local/bin/appglass-localsend") + " %U"])

    def test_wrapper_starts_the_host_binary(self):
        src = self.w.sb.read(os.path.join(os.path.dirname(__file__), "..", "shims", "ck-shim",
                                          "appglass-localsend"))
        self.assertIn('exec "$HOST" "$@"', src)
        self.assertIn("command -v localsend_app", src)


if __name__ == "__main__":
    unittest.main()
